"""Prepare data for the npz -> BVH -> Blender -> GLB route probe.

Writes /tmp/glbexp/bvh_probe_data.npz with the synthetic SMPL-H stand-in, the
per-frame local rotations re-expressed as BVH-style ZXY Euler angles, the BVH
text, and the numpy LBS reference vertices for a few frames.
"""
import sys

import numpy as np

sys.path.insert(0, "/home/beargod/projects/mocap_studio/.scratch/video-to-glb-v1/research/probe")
sys.path.insert(0, "/tmp/glbexp")
import smplh_glb as M  # noqa: E402
from make_glb import rest_joints  # noqa: E402  (plausible, non-degenerate rest skeleton)

OUT = "/tmp/glbexp"
FRAMES = int(sys.argv[1]) if len(sys.argv) > 1 else 60
FPS = 30.0


def euler_zxy_to_matrix(angles: np.ndarray) -> np.ndarray:
    """(..., 3) [z, x, y] radians -> (..., 3, 3) as Rz @ Rx @ Ry (BVH channel order)."""
    z, x, y = angles[..., 0], angles[..., 1], angles[..., 2]
    cz, sz, cx, sx, cy, sy = np.cos(z), np.sin(z), np.cos(x), np.sin(x), np.cos(y), np.sin(y)
    R = np.empty(angles.shape[:-1] + (3, 3))
    R[..., 0, 0] = cz * cy - sz * sx * sy
    R[..., 0, 1] = -sz * cx
    R[..., 0, 2] = cz * sy + sz * sx * cy
    R[..., 1, 0] = sz * cy + cz * sx * sy
    R[..., 1, 1] = cz * cx
    R[..., 1, 2] = sz * sy - cz * sx * cy
    R[..., 2, 0] = -cx * sy
    R[..., 2, 1] = sx
    R[..., 2, 2] = cx * cy
    return R


def lbs_reference(model, verts, joints, offsets, parents, rot_mats, trans, frames):
    idx, wts = M.skin_influences(model["weights"])
    out = {}
    for f in frames:
        G = np.zeros((52, 4, 4))
        for j in range(52):
            L = np.eye(4)
            L[:3, :3] = rot_mats[f, j]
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
    v_shaped, _, _ = M.rest_geometry(model, np.zeros((1, 16)))
    joints = rest_joints()
    offsets = joints.copy()
    offsets[1:] -= joints[M.PARENTS[1:]]
    parents_model = M.PARENTS
    parents = parents_model
    names = list(M.JOINT_NAMES)

    rng = np.random.default_rng(11)
    angles = rng.normal(0, 0.25, (FRAMES, 52, 3))           # [z, x, y] radians
    angles[:, 0, 2] += np.linspace(0, 0.7, FRAMES)           # root yaw (y channel)
    trans = np.stack([np.linspace(0, 0.6, FRAMES), np.zeros(FRAMES),
                      0.05 * np.sin(np.linspace(0, 5, FRAMES))], 1)
    rot_mats = euler_zxy_to_matrix(angles)

    # ---- BVH text: root OFFSET = rest pelvis, root position channel = trans ----
    kids = [[] for _ in range(52)]
    for j in range(1, 52):
        kids[parents[j]].append(j)
    order = []
    lines = ["HIERARCHY"]

    def emit(j, depth):
        pad = "  " * depth
        lines.append(f"{pad}{'ROOT' if j == 0 else 'JOINT'} {names[j]}")
        lines.append(f"{pad}{{")
        order.append(j)
        off = joints[0] if j == 0 else joints[j] - joints[parents[j]]   # variant C
        lines.append(f"{pad}  OFFSET {off[0]:.6f} {off[1]:.6f} {off[2]:.6f}")
        if j == 0:
            lines.append(f"{pad}  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation")
        else:
            lines.append(f"{pad}  CHANNELS 3 Zrotation Xrotation Yrotation")
        for c in kids[j]:
            emit(c, depth + 1)
        if not kids[j]:
            tip = joints[j] - joints[parents[j]] if j else np.array([0.0, 0.1, 0.0])
            n = np.linalg.norm(tip)
            tip = tip / n * 0.35 * n if n > 1e-9 else np.array([0.0, 0.03, 0.0])
            lines.append(f"{pad}  End Site")
            lines.append(f"{pad}  {{")
            lines.append(f"{pad}    OFFSET {tip[0]:.6f} {tip[1]:.6f} {tip[2]:.6f}")
            lines.append(f"{pad}  }}")
        lines.append(f"{pad}}}")

    emit(0, 0)
    lines += ["MOTION", f"Frames: {FRAMES}", f"Frame Time: {1.0 / FPS:.8f}"]
    for f in range(FRAMES):
        row = []
        for j in order:
            if j == 0:
                row += list(joints[0] + trans[f])   # BVH readers treat root position as absolute
            z, x, y = angles[f, j]
            row += [np.degrees(z), np.degrees(x), np.degrees(y)]
        lines.append(" ".join(f"{v:.6f}" for v in row))
    open(f"{OUT}/probe.bvh", "w").write("\n".join(lines) + "\n")

    ref = lbs_reference(model, v_shaped, joints, offsets, parents, rot_mats, trans, [0, 17, 42, 59])
    idx, wts = M.skin_influences(model["weights"])
    np.savez(f"{OUT}/bvh_probe_data.npz", v_shaped=v_shaped.astype(np.float32),
             faces=model["faces"].astype(np.int32), idx=idx, wts=wts,
             joints=joints.astype(np.float32), trans=trans.astype(np.float32),
             **{f"f{f}": v.astype(np.float32) for f, v in ref.items()})
    print("bvh + data written; joints[0] =", joints[0], "frames =", FRAMES)


if __name__ == "__main__":
    main()
