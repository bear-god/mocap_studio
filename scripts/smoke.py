#!/usr/bin/env python3
"""Smoke-test the provisioned runtime, one milestone at a time.

Each milestone runs in its own subprocess (so a failing model load cannot leave
state behind) while GPU memory is sampled in the background. Mirrors the M0–M6
table in .scratch/video-to-glb-v1/issues/05-runtime-provisioning.md.

    python scripts/smoke.py                # all milestones
    python scripts/smoke.py --only M4,M6   # a subset
    python scripts/smoke.py --list

Exit code is 0 only when every selected milestone passes.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RUNTIME = REPO / "engine" / "flowhmr"
PYBIN = REPO / "engine" / ".venv" / "bin" / "python"
EXAMPLE = "assets/example/example.mp4"

# Each milestone: command run from RUNTIME, plus fragments that must appear in
# the output for it to count as passed.
MILESTONES = [
    {
        "id": "M0",
        "name": "torch + CUDA",
        "code": (
            "import torch\n"
            "print('torch', torch.__version__)\n"
            "print('cuda', torch.cuda.is_available())\n"
            "print('device', torch.cuda.get_device_name(0))\n"
        ),
        "expect": ["cuda True", "RTX 4090"],
    },
    {
        "id": "M1",
        "name": "权重齐全（check_files）",
        "code": (
            "import sys; sys.path.insert(0, '.')\n"
            "from run_v2m_demo_generation import check_files, DEFAULT_CKPT\n"
            "check_files(DEFAULT_CKPT, static_camera=True)\n"
            "print('REQUIRED FILES OK')\n"
        ),
        "expect": ["REQUIRED FILES OK"],
    },
    {
        "id": "M2",
        "name": "SMPL-H 加载（52 关节）",
        "code": (
            "from flowhmr.core.bodymodels.smpl_skeleton import SMPLSkeleton\n"
            "model = SMPLSkeleton()\n"
            "print('j_template', tuple(model.j_template.shape))\n"
            "assert model.j_template.shape[0] == 52, 'expected SMPL-H (52 joints)'\n"
            "print('joints 52')\n"
            "print('SMPLH OK')\n"
        ),
        "expect": ["joints 52", "SMPLH OK"],
    },
    {
        "id": "M3",
        "name": "SAM3D 加载（bf16, 2.0 GB）",
        "code": (
            "import torch\n"
            "from flowhmr.utils.runtime_sam_features import build_sam3d_extractor\n"
            "build_sam3d_extractor(torch.device('cuda'))\n"
            "print('SAM3D OK')\n"
        ),
        "expect": ["SAM3D OK"],
    },
    {
        "id": "M4",
        "name": "YOLO26m 检测",
        "code": (
            "from ultralytics import YOLO\n"
            "model = YOLO('ckpts/yolo26m/yolo26m.pt')\n"
            "results = model.predict('" + EXAMPLE + "', classes=[0], imgsz=640, verbose=False)\n"
            "print('frames', len(results))\n"
        ),
        "expect": ["frames "],
    },
    {
        "id": "M5",
        "name": "Pi4 相机代码可导入",
        "code": (
            "import sys; sys.path.insert(0, '.')\n"
            "from third_party.pi4_camera.encoder import Encoder\n"
            "print('PI4 CODE OK')\n"
        ),
        "expect": ["PI4 CODE OK"],
    },
    {
        "id": "M6",
        "name": "端到端（static camera）",
        "argv": ["run_v2m_demo_generation.py", EXAMPLE, "--static_camera"],
        "expect": ["=== Done | ok=1 failed=0 ==="],
        "artifact": "output/example/flowhmr_latest.npz",
    },
]


class VramSampler:
    """Sample ``nvidia-smi`` in the background and keep the peak."""

    def __init__(self) -> None:
        self.peak_mib = 0
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def __enter__(self) -> "VramSampler":
        try:
            self._proc = subprocess.Popen(
                ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits",
                 "-i", "0", "-lms", "500"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            )
        except FileNotFoundError:
            return self
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()
        return self

    def _pump(self) -> None:
        assert self._proc and self._proc.stdout
        for line in self._proc.stdout:
            line = line.strip()
            if line.isdigit():
                self.peak_mib = max(self.peak_mib, int(line))

    def __exit__(self, *_exc) -> None:
        self._stop.set()
        if self._proc:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()


def run_milestone(step: dict) -> dict:
    argv = [str(PYBIN)]
    if "argv" in step:
        argv += step["argv"]
    else:
        argv += ["-c", step["code"]]

    print(f"\n{'=' * 78}\n{step['id']}  {step['name']}\n{'=' * 78}", flush=True)
    started = time.time()
    output: list[str] = []
    with VramSampler() as vram:
        proc = subprocess.Popen(
            argv, cwd=str(RUNTIME), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            env={**os.environ, "PYTHONPATH": str(RUNTIME)},
        )
        assert proc.stdout
        for line in proc.stdout:
            output.append(line)
            print(f"  {line.rstrip()}", flush=True)
        proc.wait()
    elapsed = time.time() - started

    text = "".join(output)
    missing = [frag for frag in step["expect"] if frag not in text]
    artifact = step.get("artifact")
    artifact_ok = None
    if artifact:
        artifact_ok = (RUNTIME / artifact).is_file()
    passed = proc.returncode == 0 and not missing and artifact_ok is not False

    return {
        "id": step["id"],
        "name": step["name"],
        "passed": passed,
        "elapsed": elapsed,
        "peak_mib": vram.peak_mib,
        "returncode": proc.returncode,
        "missing": missing,
        "artifact": artifact,
        "artifact_ok": artifact_ok,
        "tail": text.strip().splitlines()[-6:],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="运行 engine 运行时的冒烟里程碑")
    parser.add_argument("--only", help="只跑这些里程碑（逗号分隔，如 M4,M6）")
    parser.add_argument("--list", action="store_true", help="列出里程碑")
    args = parser.parse_args(argv)

    if args.list:
        for step in MILESTONES:
            print(f"{step['id']}  {step['name']}")
        return 0

    if not PYBIN.is_file():
        print(f"找不到 venv：{PYBIN}\n先运行 python scripts/provision.py", file=sys.stderr)
        return 2

    selected = MILESTONES
    if args.only:
        wanted = {s.strip().upper() for s in args.only.split(",")}
        selected = [s for s in MILESTONES if s["id"] in wanted]
        if not selected:
            parser.error(f"没有匹配的里程碑：{args.only}")

    results = []
    for step in selected:
        results.append(run_milestone(step))

    print(f"\n{'=' * 78}\n冒烟结果\n{'=' * 78}")
    print(f"{'里程碑':<5} {'结果':<4} {'耗时':>8} {'显存峰值':>10}  说明")
    for r in results:
        status = "PASS" if r["passed"] else "FAIL"
        vram = f"{r['peak_mib']} MiB" if r["peak_mib"] else "-"
        note = ""
        if r["missing"]:
            note = "缺少输出：" + ", ".join(r["missing"])
        elif r["artifact_ok"] is False:
            note = f"产物缺失：{r['artifact']}"
        elif r["returncode"] != 0:
            note = f"退出码 {r['returncode']}；末尾：{' | '.join(r['tail'][-2:])}"
        print(f"{r['id']:<5} {status:<4} {r['elapsed']:>7.1f}s {vram:>10}  {note}".rstrip())

    failed = [r for r in results if not r["passed"]]
    print()
    if failed:
        print(f"{len(failed)} 个里程碑失败：" + ", ".join(r["id"] for r in failed))
        return 1
    print(f"全部 {len(results)} 个里程碑通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
