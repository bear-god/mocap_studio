"""Exercise smplh_glb.py end to end on the repo's demo motion and on a 30 s clip.

Because the licensed SMPL-H model is not in this checkout, the body model is a
synthetic stand-in with the same array shapes (6890 verts / 13776 tris / 52
joints).  Sizes and timings therefore match the real export; only the naked-eye
shape of the body is fake.

Outputs (under /tmp/glbexp):
  demo.glb       155-frame demo motion  -> Blender cross-check
  reference.npz  numpy LBS vertices for 5 frames of demo.glb
  long.glb       900-frame (30 s @ 30 fps) synthetic motion -> size/time
"""
import json
import sys
import time

import numpy as np

sys.path.insert(0, "/home/beargod/projects/mocap_studio/.scratch/video-to-glb-v1/research/probe")
import smplh_glb as M  # noqa: E402

REPO = "/home/beargod/projects/mocap_studio/FlowHMR"
OUT = "/tmp/glbexp"
DEMO = f"{REPO}/data/rendering_data/examples/motions/flowhmr_demo.npz"


def reference_vertices(model, motion, frames):
    """glTF-semantics LBS reference:  sum_j w_ij * G_j * T(-rest_j) * v_i."""
    poses = np.asarray(motion["poses"], np.float64).reshape(-1, 52, 3)
    trans = np.asarray(motion["trans"], np.float64).reshape(-1, 3)
    verts, joints, offsets = M.rest_geometry(model, motion["betas"])
    idx, wts = M.skin_influences(model["weights"])
    parents = model["parents"]
    out = {}
    for f in frames:
        R = M.axis_angle_to_matrix(poses[f])
        G = np.zeros((52, 4, 4))
        for j in range(52):
            L = np.eye(4)
            L[:3, :3] = R[j]
            L[:3, 3] = joints[0] + trans[f] if j == 0 else offsets[j]
            G[j] = L if parents[j] < 0 else G[parents[j]] @ L
        A = np.zeros_like(G)
        for j in range(52):
            B = np.eye(4)
            B[:3, 3] = -joints[j]
            A[j] = G[j] @ B
        T = np.einsum("vk,vkab->vab", wts, A[idx])
        vh = np.concatenate([verts, np.ones((len(verts), 1))], axis=1)
        out[f] = np.einsum("vab,vb->va", T, vh)[:, :3]
    return out


def main():
    model = M.synthetic_body_model()
    demo = dict(np.load(DEMO, allow_pickle=True))
    print("demo npz:", {k: np.asarray(v).shape for k, v in demo.items()})
    print("max skin influences per vertex:", int((model["weights"] > 0).sum(1).max()))

    t0 = time.perf_counter()
    blob, stats = M.build_glb(model, demo)
    t_build = time.perf_counter() - t0
    open(f"{OUT}/demo.glb", "wb").write(blob)
    print("demo.glb", json.dumps(stats), f"build {t_build:.3f}s")

    frames = [0, 1, 40, 77, 154]
    ref = reference_vertices(model, demo, frames)
    np.savez(f"{OUT}/reference.npz", **{f"f{f}": v for f, v in ref.items()},
             frames=np.asarray(frames), faces=model["faces"])

    # --- 30 s synthetic clip: same cost as a real 900-frame export -------------
    rng = np.random.default_rng(7)
    T = 900
    long_motion = {
        "poses": rng.normal(0, 0.2, (T, 52, 3)).astype(np.float32),
        "trans": np.stack([np.linspace(0, 2.0, T), np.zeros(T),
                           0.03 * np.sin(np.linspace(0, 20, T))], 1).astype(np.float32),
        "betas": demo["betas"],
        "mocap_framerate": np.asarray(30),
    }
    long_motion["poses"][:, 0, 1] += np.linspace(0, 1.0, T)
    t0 = time.perf_counter()
    blob, stats = M.build_glb(model, long_motion)
    t_build = time.perf_counter() - t0
    open(f"{OUT}/long.glb", "wb").write(blob)
    print("long.glb", json.dumps(stats), f"build {t_build:.3f}s")

    # size breakdown
    import struct as _s
    head_len = _s.unpack("<I", blob[12:16])[0]
    print(f"  json chunk {head_len} B, bin chunk {len(blob) - 28 - head_len} B")


if __name__ == "__main__":
    main()
