#!/usr/bin/env python3
"""Provision the FlowHMR inference runtime into ``engine/``.

Idempotent and re-entrant: every step checks the current state first, so an
interrupted run can simply be started again. Steps:

    source      copy the read-only ``FlowHMR/`` submodule to ``engine/flowhmr/``
    submodules  copy ``third_party/sam-3d-body`` from FlowHMR-Windows (pinned SHA)
    pi4-code    generate ``third_party/pi4_camera/`` via the upstream script
    venv        create ``engine/.venv`` (Python 3.11) and install dependencies
    weights     download and sha256-verify every model weight
    pi4-weight  place the optional Pi4 camera weight (1.86 GB, HF only)

Layout produced (all gitignored):

    engine/
      .venv/                     Python 3.11 environment
      .downloads/                staging area for slow/optional downloads
      flowhmr/                   upstream package root (weights resolve relative to it)
        ckpts/  checkpoints/  assets/body_models/  third_party/

Usage:
    python scripts/provision.py                 # everything except the Pi4 weight
    python scripts/provision.py --only weights
    python scripts/provision.py --check         # report state, write nothing
    python scripts/provision.py --download-pi4  # also fetch the 1.86 GB Pi4 weight
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ENGINE = REPO / "engine"
RUNTIME = ENGINE / "flowhmr"
VENV = ENGINE / ".venv"
DOWNLOADS = ENGINE / ".downloads"
PYBIN = VENV / "bin" / "python"

UPSTREAM = REPO / "FlowHMR"
# Fallback when the nested ``FlowHMR/third_party/sam-3d-body`` submodule is not initialized.
DEFAULT_SAM3D_SRC = Path("/home/beargod/projects/FlowHMR-Windows/third_party/sam-3d-body")
SAM3D_PINNED = "b5c765a0d89d789985e186d396315e7590887b94"
PI4_REVISION = "32dfbea9ce6268ea17446208a804710df9475c32"

MS = "https://www.modelscope.cn/models"
RAW_GH = "https://raw.githubusercontent.com"

# Copy filters for the upstream snapshot. Weight dirs and generated checkouts are
# left alone so that re-running ``source`` can never clobber a downloaded weight.
SOURCE_EXCLUDE_REL = {
    "assets/body_models",
    "third_party/pi4_camera",
    "third_party/sam-3d-body",
    "third_party/vggt-omega",
    "third_party/YOLOX",
    "third_party/PerpetualHumanoidControl",
}
SOURCE_EXCLUDE_NAMES = {".git", ".venv", "output", "runs", "ckpts", "checkpoints", "node_modules"}

# Every weight the default (static-camera) inference path needs, plus two optional
# ones. ``sha256`` is the pinned upstream value verified in
# .scratch/video-to-glb-v1/research/env-provisioning.md §3.
WEIGHTS = [
    {
        "label": "FlowHMR 权重",
        "dest": "checkpoints/flowhmr_latest/flowhmr_latest.ckpt",
        "url": f"{MS}/zkwang2001/flowhmr/resolve/master/flowhmr_latest/flowhmr_latest.ckpt",
        "size": 1_841_702_021,
        "sha256": "b7eb06b119feaf5ad7287bafdb2fff38d42dfc22ea9d256f8cdd2ada26dfc53a",
        "license": "FlowHMR Model Weights License（非商业）",
    },
    {
        "label": "FlowHMR 配置",
        "dest": "checkpoints/flowhmr_latest/config.yml",
        "url": f"{MS}/zkwang2001/flowhmr/resolve/master/flowhmr_latest/config.yml",
        "size": 3_067,
        "sha256": "5deae01800c031975558bf9675819e8d1e24803414f692b8b5c2196b266c64d7",
        "license": "同上",
    },
    {
        "label": "SAM3D 主干",
        "dest": "ckpts/sam-3d-body-dinov3/model.ckpt",
        "url": f"{MS}/facebook/sam-3d-body-dinov3/resolve/master/model.ckpt",
        "size": 2_109_129_346,
        "sha256": "b5a2f9d305dd02626b967aa2e86021fba07065df66ce7a7e00ffb9664f150abf",
        "license": "SAM License（Meta，官方 gated；此处为字节一致的 ModelScope 镜像）",
    },
    {
        "label": "SAM3D MHR 头",
        "dest": "ckpts/sam-3d-body-dinov3/assets/mhr_model.pt",
        "url": f"{MS}/facebook/sam-3d-body-dinov3/resolve/master/assets/mhr_model.pt",
        "size": 696_110_248,
        "sha256": "352e271a6c42729c68554ceaea0c955e866970160c31e35506d782dc0f7377bc",
        "license": "同上",
    },
    {
        "label": "SAM3D 配置",
        "dest": "ckpts/sam-3d-body-dinov3/model_config.yaml",
        "url": f"{MS}/facebook/sam-3d-body-dinov3/resolve/master/model_config.yaml",
        "size": 1_488,
        "sha256": "1012fc3f39cb5e90e3f8fbadf7bded31604bfafdce0321d17a7c1a2d3f08b88d",
        "license": "同上",
    },
    {
        "label": "YOLO26m 检测器",
        "dest": "ckpts/yolo26m/yolo26m.pt",
        "url": f"{MS}/Ultralytics/YOLO26/resolve/master/yolo26m.pt",
        "size": 44_255_705,
        "sha256": None,  # upstream publishes no LFS digest; size + loader check only
        "license": "AGPL-3.0（Ultralytics）",
    },
    {
        "label": "SMPL-H 中性体型",
        "dest": "assets/body_models/smplh/neutral/model.npz",
        "url": "https://huggingface.co/Tevior/smplh/resolve/main/neutral/model.npz",
        "size": 87_259_106,
        "sha256": "a60a7e29d33f09ef1a6352907e2f485e161f471330ca40592764374063e751df",
        "license": "SMPL-H / MANO（非商业研究；社区镜像，禁止再分发）",
        "staging": "smplh/neutral/model.npz",
        "parallel": {"chunk": 524_288, "conc": 30},
    },
    {
        "label": "SMPL 关节回归器",
        "dest": "assets/body_models/smpl_neutral_J_regressor.pt",
        "url": f"{RAW_GH}/zju3dv/GVHMR/main/hmr4d/utils/body_model/smpl_neutral_J_regressor.pt",
        "size": 662_187,
        "sha256": "70e3213bd30fe8d8ce37b54675282745e406f915a51511a003aeff99b6da04cf",
        "license": "GVHMR 仓库许可",
    },
    {
        "label": "Pi4 相机（可选）",
        "dest": "ckpts/pi4/model.safetensors",
        "url": "https://huggingface.co/yyfz233/Pi4/resolve/main/model.safetensors",
        "size": 1_995_767_812,
        "sha256": "fefacac1fb3d23d33c628c41f40d3ce3be98ca064c271948371805db7b5a0e69",
        "license": "CC-BY-NC-4.0",
        "staging": "pi4/model.safetensors",
        "parallel": {"chunk": 524_288, "conc": 64},
        "optional": True,
    },
]

ALL_STEPS = ("source", "submodules", "pi4-code", "venv", "weights", "pi4-weight")


class ProvisionError(RuntimeError):
    pass


# --------------------------------------------------------------------------- utils


def log(msg: str) -> None:
    print(msg, flush=True)


def sha256_of(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def verify(path: Path, size: int, sha256: str | None) -> tuple[bool, str]:
    if not path.is_file():
        return False, "缺失"
    actual = path.stat().st_size
    if actual != size:
        return False, f"大小 {actual:,} B ≠ {size:,} B"
    if sha256:
        got = sha256_of(path)
        if got != sha256:
            return False, f"sha256 {got[:12]}… ≠ {sha256[:12]}…"
    return True, "校验通过"


def run(cmd: list[str], *, cwd: Path | None = None, env: dict | None = None, check: bool = True) -> int:
    printable = " ".join(str(c) for c in cmd)
    log(f"  $ {printable}" + (f"   (cwd={cwd})" if cwd else ""))
    proc = subprocess.run([str(c) for c in cmd], cwd=None if cwd is None else str(cwd), env=env)
    if check and proc.returncode != 0:
        raise ProvisionError(f"命令失败（退出码 {proc.returncode}）：{printable}")
    return proc.returncode


def copy_tree(src: Path, dst: Path, ignore, label: str) -> int:
    """Merge ``src`` into ``dst`` without deleting anything already there."""
    dst.mkdir(parents=True, exist_ok=True)
    expected = _count_files(src, ignore)
    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=ignore, copy_function=shutil.copy2)
    log(f"  [{label}] {expected} 个源文件 → {dst}")
    return expected


def _count_files(root: Path, ignore) -> int:
    total = 0
    for dirpath, dirnames, filenames in os.walk(root):
        ignored = set(ignore(dirpath, dirnames + filenames))
        dirnames[:] = [d for d in dirnames if d not in ignored]
        total += len([f for f in filenames if f not in ignored])
    return total


def download(url: str, dest: Path, size: int, sha256: str | None, label: str) -> None:
    """Streaming download with Range resume and retry; verifies before publishing."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    for attempt in range(1, 6):
        have = part.stat().st_size if part.exists() else 0
        if have >= size:
            have = 0
            part.unlink()
        headers = {"User-Agent": "mocap-studio-provision/1"}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=120) as resp:
                mode = "ab" if have and resp.status == 206 else "wb"
                if mode == "wb":
                    have = 0
                start_bytes, t0, last = have, time.time(), 0.0
                with part.open(mode) as fh:
                    while True:
                        block = resp.read(1 << 20)
                        if not block:
                            break
                        fh.write(block)
                        now = time.time()
                        if now - last > 5:
                            done = part.stat().st_size
                            speed = (done - start_bytes) / max(now - t0, 1e-9)
                            log(f"    {label} {done / 1e6:8.1f} / {size / 1e6:.1f} MB "
                                f"({done * 100 / size:5.1f}%) {speed / 1e6:5.1f} MB/s")
                            last = now
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            log(f"    下载中断（第 {attempt} 次）：{exc}")
        ok, why = verify(part, size, sha256)
        if ok:
            part.replace(dest)
            return
        log(f"    {why}，重试")
        time.sleep(min(2 * attempt, 10))
    raise ProvisionError(f"{label}：下载失败，最后状态 {verify(part, size, sha256)[1]}")


def fetch_parallel(url: str, dest: Path, size: int, sha256: str | None, *, chunk: int, conc: int) -> None:
    env = dict(os.environ)
    env.update(URL=url, SIZE=str(size), OUT=str(dest), CHUNK=str(chunk), CONC=str(conc))
    if sha256:
        env["SHA256"] = sha256
    run(["bash", REPO / "scripts" / "fetch_parallel.sh"], env=env)


# --------------------------------------------------------------------------- steps


def step_source(args: argparse.Namespace) -> None:
    log("[source] 复制上游 submodule FlowHMR/ → engine/flowhmr/")
    if not UPSTREAM.is_dir():
        raise ProvisionError(f"找不到 FlowHMR 子模块：{UPSTREAM}（先运行 git submodule update --init FlowHMR）")

    def ignore(dirpath: str, names: list[str]) -> list[str]:
        rel = Path(dirpath).relative_to(UPSTREAM)
        skipped = []
        for name in names:
            if name in SOURCE_EXCLUDE_NAMES or name.endswith((".pyc", ".pyo")):
                skipped.append(name)
            elif (rel / name).as_posix() in SOURCE_EXCLUDE_REL:
                skipped.append(name)
        return skipped

    copy_tree(UPSTREAM, RUNTIME, ignore, "source")
    for required in ("run_v2m_demo_generation.py", "requirements.txt", "tools/setup_pi4_camera.py"):
        if not (RUNTIME / required).is_file():
            raise ProvisionError(f"复制后缺少关键文件：{RUNTIME / required}")


def step_submodules(args: argparse.Namespace) -> None:
    nested = UPSTREAM / "third_party" / "sam-3d-body"
    if args.sam3d_src:
        src = Path(args.sam3d_src)
    elif (nested / ".git").exists():
        src = nested
    else:
        src = DEFAULT_SAM3D_SRC
    log(f"[submodules] 复制 third_party/sam-3d-body ← {src}")
    if not (src / ".git").exists():
        raise ProvisionError(f"源目录不是 git 检出，无法校验 pinned SHA：{src}")
    head = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    if head != SAM3D_PINNED:
        raise ProvisionError(f"sam-3d-body HEAD {head} ≠ 上游 pinned {SAM3D_PINNED}")
    dirty = subprocess.run(["git", "-C", str(src), "status", "--porcelain"],
                           capture_output=True, text=True, check=True).stdout.strip()
    if dirty:
        raise ProvisionError(f"源目录工作区不干净，共 {len(dirty.splitlines())} 项改动")
    tracked = subprocess.run(["git", "-C", str(src), "ls-files"],
                             capture_output=True, text=True, check=True).stdout.splitlines()
    tracked = [name for name in tracked if name.strip()]
    log(f"  HEAD {head[:12]} 与上游一致，{len(tracked)} 个跟踪文件，工作区干净")

    def ignore(_dirpath: str, names: list[str]) -> list[str]:
        return [n for n in names if n in {".git", "__pycache__"} or n.endswith(".pyc")]

    dst = RUNTIME / "third_party" / "sam-3d-body"
    copied = copy_tree(src, dst, ignore, "sam-3d-body")
    if copied < len(tracked):
        raise ProvisionError(f"只复制了 {copied} 个文件，期望 ≥ {len(tracked)}")
    if not (dst / "sam_3d_body" / "__init__.py").is_file():
        raise ProvisionError(f"复制后缺少 sam_3d_body/__init__.py：{dst}")


def step_pi4_code(args: argparse.Namespace) -> None:
    log("[pi4-code] 生成 third_party/pi4_camera/（13 个文件，走 api.github.com）")
    script = RUNTIME / "tools" / "setup_pi4_camera.py"
    revision = RUNTIME / "third_party" / "pi4_camera" / "REVISION"
    if revision.is_file() and revision.read_text().strip() == PI4_REVISION:
        log(f"  已就绪，REVISION={PI4_REVISION[:12]}")
        return
    run([sys.executable, script], cwd=RUNTIME)
    if not revision.is_file():
        raise ProvisionError("setup_pi4_camera.py 未生成 REVISION 文件")
    got = revision.read_text().strip()
    if got != PI4_REVISION:
        raise ProvisionError(f"pi4_camera REVISION {got[:12]} ≠ 期望 {PI4_REVISION[:12]}")
    files = [p for p in (RUNTIME / "third_party" / "pi4_camera").rglob("*") if p.is_file()]
    log(f"  OK：{len(files)} 个文件，REVISION={PI4_REVISION[:12]}")


ALIYUN_INDEX = "https://mirrors.aliyun.com/pypi/simple/"
ALIYUN_TORCH = "https://mirrors.aliyun.com/pytorch-wheels/cu118/"


def step_venv(args: argparse.Namespace) -> None:
    log("[venv] Python 3.11 环境 + 依赖（优先命中 ~/.cache/uv）")
    if not PYBIN.is_file():
        run(["uv", "venv", "--python", "3.11", "--allow-existing", VENV])
    else:
        log(f"  复用已有 venv：{VENV}")

    constraints = ENGINE / "constraints.txt"
    constraints.write_text("torch==2.5.1+cu118\ntorchvision==0.20.1+cu118\nnumpy<2\n")
    notorch = ENGINE / "requirements.notorch.txt"
    lines = (RUNTIME / "requirements.txt").read_text().splitlines()
    kept = [ln for ln in lines
            if not ln.startswith(("--extra-index-url", "torch==", "torchvision=="))]
    notorch.write_text("\n".join(kept) + "\n")

    py = ["--python", PYBIN]
    offline = run(
        ["uv", "pip", "install", *py, "--offline",
         "--index-url", ALIYUN_INDEX, "--find-links", ALIYUN_TORCH,
         "-r", RUNTIME / "requirements.txt", "-r", RUNTIME / "tools" / "web" / "requirements.txt"],
        check=False,
    )
    if offline != 0:
        log("  离线安装未命中缓存，改走阿里云（torch 单独装，避免被 pytorch-lightning 换成 CPU 版）")
        run(["uv", "pip", "install", *py,
             "--index-url", ALIYUN_INDEX, "--find-links", ALIYUN_TORCH,
             "torch==2.5.1+cu118", "torchvision==0.20.1+cu118"])
        run(["uv", "pip", "install", *py, "--index-url", ALIYUN_INDEX,
             "--constraints", constraints,
             "-r", notorch, "-r", RUNTIME / "tools" / "web" / "requirements.txt"])

    probe = (
        "import numpy, torch, ultralytics\n"
        "print('torch', torch.__version__)\n"
        "print('numpy', numpy.__version__)\n"
        "print('ultralytics', ultralytics.__version__)\n"
        "print('cuda', torch.cuda.is_available())\n"
        "print('device', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'n/a')\n"
    )
    run([PYBIN, "-c", probe], cwd=RUNTIME)


def _place_weight(weight: dict, *, download_pi4: bool) -> str:
    dest = RUNTIME / weight["dest"]
    ok, why = verify(dest, weight["size"], weight["sha256"])
    if ok:
        return "已就绪"

    staging = DOWNLOADS / weight["staging"] if weight.get("staging") else None
    if staging and staging.is_file():
        stage_ok, _ = verify(staging, weight["size"], weight["sha256"])
        if stage_ok:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(staging, dest)
            return "从 staging 复制"

    if weight.get("optional") and not download_pi4:
        return f"跳过（可选；{why}）"

    if dest.exists():
        dest.unlink()
    if weight.get("parallel"):
        log(f"  分块并行下载：{weight['label']}")
        fetch_parallel(weight["url"], dest, weight["size"], weight["sha256"],
                       chunk=weight["parallel"]["chunk"], conc=weight["parallel"]["conc"])
    else:
        log(f"  下载：{weight['label']}")
        download(weight["url"], dest, weight["size"], weight["sha256"], weight["label"])

    ok, why = verify(dest, weight["size"], weight["sha256"])
    if not ok:
        raise ProvisionError(f"{weight['label']} 下载后仍未通过校验：{why}")
    return "已下载"


def step_weights(args: argparse.Namespace, *, only_pi4: bool = False) -> None:
    log("[weights] 校验并补齐权重（每项打印大小 + sha256）")
    for weight in WEIGHTS:
        if only_pi4 != bool(weight.get("optional")):
            continue
        status = _place_weight(weight, download_pi4=args.download_pi4)
        log(f"  - {weight['label']:<22} {status:<24} {weight['size']:>13,} B  {weight['dest']}")


def step_pi4_weight(args: argparse.Namespace) -> None:
    step_weights(args, only_pi4=True)


STEPS = {
    "source": step_source,
    "submodules": step_submodules,
    "pi4-code": step_pi4_code,
    "venv": step_venv,
    "weights": step_weights,
    "pi4-weight": step_pi4_weight,
}


# --------------------------------------------------------------------------- report


def report() -> int:
    log("engine 运行时状态：\n")
    rows: list[tuple[str, str, str, bool]] = []  # label, status, note, required

    def add(label: str, present: bool, note: str, required: bool = True) -> None:
        rows.append((label, "OK" if present else ("缺失" if required else "可选"), note, required))

    add("运行时源码", (RUNTIME / "run_v2m_demo_generation.py").is_file(), str(RUNTIME))
    add("sam-3d-body", (RUNTIME / "third_party" / "sam-3d-body" / "sam_3d_body"
                        / "__init__.py").is_file(), "")
    add("pi4_camera 代码", (RUNTIME / "third_party" / "pi4_camera" / "REVISION").is_file(), "")
    add("Python venv", PYBIN.is_file(), str(PYBIN))
    for weight in WEIGHTS:
        ok, why = verify(RUNTIME / weight["dest"], weight["size"], weight["sha256"])
        note = ""
        if not ok:
            note = why
            if weight.get("staging") and (DOWNLOADS / weight["staging"]).is_file():
                note = "暂存已就绪，跑一次 provision 即可落位"
        add(weight["label"], ok, note, required=not weight.get("optional"))

    for label, status, note, _required in rows:
        log(f"  {status:<4} {label:<22} {note}")

    required_missing = [r for r in rows if r[3] and r[1] != "OK"]
    optional_missing = [r for r in rows if not r[3] and r[1] != "OK"]
    log("")
    if required_missing:
        log(f"{len(required_missing)} 项必需组件未就绪。运行 `python scripts/provision.py` 补齐。")
        return 1
    if optional_missing:
        log(f"必需组件齐全；{len(optional_missing)} 项可选组件未就绪（Pi4 相机权重，"
            f"需要时用 `--only pi4-weight --download-pi4`）。")
    log("可以开始冒烟：`python scripts/smoke.py`")
    return 0


# --------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把 FlowHMR 推理运行时准备到 engine/")
    parser.add_argument("--only", help="只跑这些步骤（逗号分隔）")
    parser.add_argument("--skip", default="", help="跳过这些步骤（逗号分隔）")
    parser.add_argument("--check", action="store_true", help="只报告状态，不写盘")
    parser.add_argument("--download-pi4", action="store_true",
                        help="同时下载 1.86 GB 的 Pi4 相机权重（约 76 分钟）")
    parser.add_argument("--sam3d-src", default=None,
                        help="sam-3d-body 的本地 git 检出目录（默认优先用 FlowHMR 子模块内已初始化的 "
                             "third_party/sam-3d-body，否则用本机 FlowHMR-Windows）")
    args = parser.parse_args(argv)

    if args.check:
        return report()

    selected = [s.strip() for s in args.only.split(",")] if args.only else list(ALL_STEPS)
    skipped = {s.strip() for s in args.skip.split(",") if s.strip()}
    unknown = [s for s in selected if s not in STEPS]
    if unknown:
        parser.error(f"未知步骤：{', '.join(unknown)}；可选：{', '.join(ALL_STEPS)}")

    t_start = time.time()
    for name in selected:
        if name in skipped:
            log(f"[{name}] 跳过")
            continue
        t0 = time.time()
        STEPS[name](args)
        log(f"[{name}] 完成，用时 {time.time() - t0:.1f}s\n")
    log(f"全部完成，总用时 {(time.time() - t_start) / 60:.1f} 分钟")
    return report()


if __name__ == "__main__":
    sys.exit(main())
