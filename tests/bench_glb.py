"""Reproducible size/time checks for the GLB exporter (no GPU, no real weights).

Writes everything under ``output/glb_bench/`` (gitignored):

- ``demo.glb``   — the repo's real 155-frame demo motion, synthetic body model;
- ``long.glb``   — a synthetic 900-frame (30 s) clip, same shapes as a real run;
- ``demo_reference.npz`` — numpy LBS vertices for a few demo frames, for
  ``worker/glb/validate_glb_blender.py``.

Usage::

    .venv/bin/python tests/bench_glb.py [--out-dir output/glb_bench]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import lbs_reference, synthetic  # noqa: E402
from worker.glb import build_glb, validated_body_model  # noqa: E402

DEMO_NPZ = (REPO_ROOT / "FlowHMR" / "data" / "rendering_data" / "examples"
            / "motions" / "flowhmr_demo.npz")


def _timed_build(model, motion):
    start = time.perf_counter()
    blob, stats = build_glb(model, motion)
    return blob, stats, time.perf_counter() - start


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default="output/glb_bench")
    args = parser.parse_args(argv)
    out = REPO_ROOT / args.out_dir
    out.mkdir(parents=True, exist_ok=True)

    model = validated_body_model(synthetic.synthetic_body_model(), source="synthetic")
    report = {}

    if DEMO_NPZ.is_file():
        demo = dict(np.load(DEMO_NPZ, allow_pickle=True))
        blob, stats, seconds = _timed_build(model, demo)
        (out / "demo.glb").write_bytes(blob)
        frames = [0, 77, 154]
        reference = lbs_reference.reference_vertices(model, demo, frames)
        np.savez(out / "demo_reference.npz", frames=np.asarray(frames),
                 **{f"f{frame}": vertices for frame, vertices in reference.items()})
        report["demo"] = dict(stats, seconds=round(seconds, 4))
    else:
        report["demo"] = "skipped: vendored demo npz not found"

    rng = np.random.default_rng(7)
    frames = 900
    motion = {
        "poses": (rng.normal(0, 0.2, (frames, 52, 3))).astype(np.float32),
        "trans": np.stack([np.linspace(0, 2.0, frames), np.zeros(frames),
                           0.03 * np.sin(np.linspace(0, 20, frames))], axis=1).astype(np.float32),
        "betas": np.zeros((1, 16), dtype=np.float32),
        "mocap_framerate": np.asarray(30, dtype=np.float32),
    }
    motion["poses"][:, 0, 1] += np.linspace(0, 1.0, frames)
    blob, stats, seconds = _timed_build(model, motion)
    (out / "long.glb").write_bytes(blob)
    report["long"] = dict(stats, seconds=round(seconds, 4))

    print(json.dumps(report, indent=2, sort_keys=True))
    print(f"\nartifacts under {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
