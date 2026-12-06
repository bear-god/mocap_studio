"""Write a synthetic fixture (npz + GLB + LBS reference) for the Blender check.

No licensed body model or GPU is involved: the body model is a random point cloud
with the real SMPL-H array shapes, and the motion is a smooth synthetic clip.

Usage::

    python tests/make_blender_fixture.py /tmp/mocap_glb_check
    blender -b --factory-startup --python-exit-code 1 \\
        -P worker/glb/validate_glb_blender.py -- \\
        /tmp/mocap_glb_check/synthetic.glb \\
        --reference /tmp/mocap_glb_check/reference.npz

With a real SMPL-H ``model.npz`` (after the provisioning ticket) export a real
clip with ``worker.glb.npz_to_glb``, build a reference from the same npz with
``tests/lbs_reference.py`` and pass both to the same Blender script.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import lbs_reference, synthetic  # noqa: E402
from worker.glb import export_npz_to_glb, validated_body_model  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out_dir", help="directory for the generated fixture")
    parser.add_argument("--frames", default="0,1,2,4,7",
                        help="comma-separated frames to keep in the reference (default: %(default)s)")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args(argv)

    out = Path(args.out_dir).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    motion_frames = 8
    model_arrays = synthetic.synthetic_body_model(seed=args.seed)
    motion = synthetic.synthetic_motion(frames=motion_frames, seed=args.seed + 100)
    model_path = out / "model.npz"
    motion_path = out / "motion.npz"
    synthetic.write_npz(model_path, model_arrays)
    synthetic.write_npz(motion_path, motion)

    glb_path = out / "synthetic.glb"
    stats = export_npz_to_glb(motion_path, model_path, glb_path)

    model = validated_body_model(model_arrays, source="synthetic")
    frames = [int(item) for item in args.frames.split(",") if item.strip()]
    frames = [frame for frame in frames if 0 <= frame < motion_frames]
    reference = lbs_reference.reference_vertices(model, motion, frames)
    reference_path = out / "reference.npz"
    np.savez(reference_path, frames=np.asarray(frames),
             **{f"f{frame}": vertices for frame, vertices in reference.items()})

    print(json.dumps({
        "model_npz": str(model_path),
        "motion_npz": str(motion_path),
        "glb": str(glb_path),
        "reference_npz": str(reference_path),
        "frames": frames,
        "export_stats": {key: stats[key] for key in
                         ("frames", "vertices", "triangles", "joints", "glb_bytes")},
    }, indent=2, sort_keys=True))
    print("\nNext:")
    print(f"  blender -b --factory-startup --python-exit-code 1 \\\n"
          f"      -P worker/glb/validate_glb_blender.py -- {glb_path} \\\n"
          f"      --reference {reference_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
