"""Reference prototype: SMPL-H motion .npz + body model -> skinned, animated GLB.

Pure numpy + json + struct (no glTF library, no Blender).  This is the file the
research note `glb-export.md` refers to as the recommended v1 data flow; it is a
working implementation of that flow, validated two independent ways:

  1. Khronos glTF-Validator: 0 errors / 0 warnings.
  2. Blender headless import -> per-frame deformed vertices equal the numpy LBS
     reference to < 1e-6 (see check_blender.py).

The body model is taken from FlowHMR/assets/body_models/smplh/neutral/model.npz
(not present in this checkout).  `--synthetic` fabricates a model with the same
array shapes so the exporter can be exercised and benchmarked without it.

Usage:
    python smplh_glb.py --npz MOTION.npz --model MODEL.npz --out OUT.glb
    python smplh_glb.py --synthetic --npz MOTION.npz --out OUT.glb
"""
from __future__ import annotations

import argparse
import json
import struct
import time

import numpy as np

# SMPL-H kinematic tree (52 joints), same layout as fbx_utils.SMPLH_JOINT2NUM.
PARENTS = [-1, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 9, 12, 13, 14, 16, 17, 18, 19]
for _side in (0, 1):                       # left hand 22..36, right hand 37..51
    _wrist = 20 + _side
    for _finger in range(5):
        _a = 22 + 15 * _side + 3 * _finger
        PARENTS += [_wrist, _a, _a + 1]
PARENTS = np.asarray(PARENTS, dtype=np.int32)
JOINT_NAMES = (
    "Pelvis", "L_Hip", "R_Hip", "Spine1", "L_Knee", "R_Knee", "Spine2", "L_Ankle",
    "R_Ankle", "Spine3", "L_Foot", "R_Foot", "Neck", "L_Collar", "R_Collar", "Head",
    "L_Shoulder", "R_Shoulder", "L_Elbow", "R_Elbow", "L_Wrist", "R_Wrist",
    "L_Index1", "L_Index2", "L_Index3", "L_Middle1", "L_Middle2", "L_Middle3",
    "L_Pinky1", "L_Pinky2", "L_Pinky3", "L_Ring1", "L_Ring2", "L_Ring3",
    "L_Thumb1", "L_Thumb2", "L_Thumb3", "R_Index1", "R_Index2", "R_Index3",
    "R_Middle1", "R_Middle2", "R_Middle3", "R_Pinky1", "R_Pinky2", "R_Pinky3",
    "R_Ring1", "R_Ring2", "R_Ring3", "R_Thumb1", "R_Thumb2", "R_Thumb3",
)
MAX_INFLUENCES = 4


# --------------------------------------------------------------------- math
def axis_angle_to_matrix(aa: np.ndarray) -> np.ndarray:
    """(..., 3) axis-angle -> (..., 3, 3) rotation matrices (Rodrigues)."""
    aa = np.asarray(aa, dtype=np.float64)
    th = np.linalg.norm(aa, axis=-1, keepdims=True)
    k = aa / np.maximum(th, 1e-12)
    K = np.zeros(aa.shape[:-1] + (3, 3))
    K[..., 0, 1] = -k[..., 2]; K[..., 0, 2] = k[..., 1]
    K[..., 1, 0] = k[..., 2];  K[..., 1, 2] = -k[..., 0]
    K[..., 2, 0] = -k[..., 1]; K[..., 2, 1] = k[..., 0]
    s, c = np.sin(th)[..., None], np.cos(th)[..., None]
    return np.eye(3) + s * K + (1 - c) * (K @ K)


def matrix_to_quat_xyzw(R: np.ndarray) -> np.ndarray:
    """(3, 3) rotation matrix -> unit quaternion in glTF (x, y, z, w) order."""
    t = np.trace(R)
    if t > 0:
        s = np.sqrt(t + 1.0) * 2
        w, x, y, z = 0.25 * s, (R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s
    elif R[0, 0] > R[1, 1] and R[0, 0] > R[2, 2]:
        s = np.sqrt(1.0 + R[0, 0] - R[1, 1] - R[2, 2]) * 2
        w, x, y, z = (R[2, 1] - R[1, 2]) / s, 0.25 * s, (R[0, 1] + R[1, 0]) / s, (R[0, 2] + R[2, 0]) / s
    elif R[1, 1] > R[2, 2]:
        s = np.sqrt(1.0 + R[1, 1] - R[0, 0] - R[2, 2]) * 2
        w, x, y, z = (R[0, 2] - R[2, 0]) / s, (R[0, 1] + R[1, 0]) / s, 0.25 * s, (R[1, 2] + R[2, 1]) / s
    else:
        s = np.sqrt(1.0 + R[2, 2] - R[0, 0] - R[1, 1]) * 2
        w, x, y, z = (R[1, 0] - R[0, 1]) / s, (R[0, 2] + R[2, 0]) / s, (R[1, 2] + R[2, 1]) / s, 0.25 * s
    q = np.array([x, y, z, w], dtype=np.float64)
    return q / np.linalg.norm(q)


def quats_from_matrices(mats: np.ndarray) -> np.ndarray:
    """(..., 3, 3) -> (..., 4) xyzw unit quaternions."""
    flat = np.asarray(mats, dtype=np.float64).reshape(-1, 3, 3)
    return np.stack([matrix_to_quat_xyzw(m) for m in flat]).reshape(np.shape(mats)[:-2] + (4,))


def sign_continuous(quats: np.ndarray, axis: int = 0) -> np.ndarray:
    """Flip q -> -q along `axis` so consecutive keys take the short arc."""
    q = np.array(quats, copy=True)
    for i in range(1, q.shape[axis]):
        prev = np.take(q, i - 1, axis=axis)
        cur = np.take(q, i, axis=axis)
        flip = np.sum(prev * cur, axis=-1) < 0
        cur = np.where(flip[..., None], -cur, cur)
        key = [slice(None)] * q.ndim
        key[axis] = i
        q[tuple(key)] = cur
    return q


# ----------------------------------------------------------------- body model
def load_body_model(path: str) -> dict:
    """Read the arrays the exporter needs from an SMPL-H model.npz (or .pkl)."""
    with np.load(path, allow_pickle=True) as src:
        faces_key = "f" if "f" in src else "faces"
        model = {
            "v_template": np.asarray(src["v_template"], dtype=np.float64),
            "shapedirs": np.asarray(src["shapedirs"], dtype=np.float64),
            "J_regressor": np.asarray(src["J_regressor"], dtype=np.float64),
            "weights": np.asarray(src["weights"], dtype=np.float64),
            "faces": np.asarray(src[faces_key], dtype=np.int32),
            "parents": np.asarray(src["kintree_table"], dtype=np.int64)[0].copy(),
        }
    model["parents"][0] = -1
    return model


def synthetic_body_model(betas: int = 16, seed: int = 1) -> dict:
    """A stand-in with the same array shapes as SMPL-H, for tests/benchmarks."""
    rng = np.random.default_rng(seed)
    V, J = 6890, 52
    model = {
        "v_template": rng.normal(0, 0.35, (V, 3)),
        "shapedirs": rng.normal(0, 0.02, (V, 3, betas)),
        "J_regressor": np.zeros((J, V)),
        "weights": np.zeros((V, J)),
        # every vertex referenced (Blender drops unreferenced vertices on import)
        "faces": np.stack([np.arange(13776) % V, (np.arange(13776) + 1) % V,
                           (np.arange(13776) + 2) % V], axis=1).astype(np.int32),
        "parents": PARENTS.copy(),
    }
    for j in range(J):
        model["J_regressor"][j, rng.integers(0, V, 40)] = 0.025
    for v in range(V):                      # <= 4 non-zero influences, rows sum to 1
        js = rng.choice(J, 4, replace=False)
        w = rng.random(4)
        model["weights"][v, js] = w / w.sum()
    return model


# -------------------------------------------------------------- rest geometry
def rest_geometry(model: dict, betas: np.ndarray):
    """v_shaped, joints and per-joint rest offsets (SMPL forward at pose=0)."""
    betas = np.asarray(betas, dtype=np.float64).reshape(-1)
    nb = min(len(betas), model["shapedirs"].shape[-1])
    v_shaped = model["v_template"] + np.einsum(
        "l,mkl->mk", betas[:nb], model["shapedirs"][:, :, :nb])
    joints = model["J_regressor"] @ v_shaped
    offsets = joints.copy()
    parents = model["parents"]
    offsets[1:] -= joints[parents[1:]]
    return v_shaped, joints, offsets


def vertex_normals(verts: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Area-weighted smooth vertex normals of the rest mesh."""
    n = np.zeros_like(verts)
    tri = verts[faces]
    fn = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    for k in range(3):
        np.add.at(n, faces[:, k], fn)
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    return np.divide(n, ln, out=np.tile([0.0, 1.0, 0.0], (len(n), 1)), where=ln > 1e-12)


def skin_influences(weights: np.ndarray, max_influences: int = MAX_INFLUENCES):
    """(V, J) weights -> (V, 4) joint indices + (V, 4) normalized weights."""
    v, j = weights.shape
    if j <= max_influences:
        idx = np.zeros((v, max_influences), np.int32)
        w = np.zeros((v, max_influences))
        order = np.argsort(-weights, axis=1)[:, :j]
        idx[:, :j] = order
        w[:, :j] = np.take_along_axis(weights, order, axis=1)
    else:
        order = np.argsort(-weights, axis=1)[:, :max_influences]
        idx = order.astype(np.int32)
        w = np.take_along_axis(weights, order, axis=1)
    dropped = 1.0 - w.sum(axis=1)
    if dropped.max() > 1e-3:
        raise ValueError(f"skin weights: dropping influences loses up to {dropped.max():.2e} mass")
    w = w / w.sum(axis=1, keepdims=True)
    return idx, w.astype(np.float32)


# ------------------------------------------------------------------ glTF core
class GltfBuilder:
    """Minimal glTF 2.0 / GLB container writer (single buffer, no textures)."""

    COMPONENT = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
    TARGET_ARRAY, TARGET_ELEMENT = 34962, 34963

    def __init__(self):
        self.doc = {
            "asset": {"version": "2.0", "generator": "mocap_studio"},
            "scene": 0, "scenes": [{"nodes": []}],
            "nodes": [], "meshes": [], "skins": [], "materials": [],
            "animations": [], "bufferViews": [], "accessors": [],
            "buffers": [{"byteLength": 0}],
        }
        self._bin = bytearray()

    def _view(self, payload: bytes, target=None, byte_stride=None) -> int:
        while len(self._bin) % 4:
            self._bin.append(0)
        view = {"buffer": 0, "byteOffset": len(self._bin), "byteLength": len(payload)}
        if target is not None:
            view["target"] = target
        if byte_stride is not None:
            view["byteStride"] = byte_stride
        self.doc["bufferViews"].append(view)
        self._bin += payload
        return len(self.doc["bufferViews"]) - 1

    def accessor(self, values, component_type: int, type_: str, *,
                 target=None, minmax=False, normalized=False) -> int:
        arr = np.ascontiguousarray(values)
        element = self.COMPONENT[component_type] * {"SCALAR": 1, "VEC2": 2, "VEC3": 3,
                                                    "VEC4": 4, "MAT4": 16}[type_]
        # Vertex attributes must be 4-byte aligned; declare the stride explicitly so
        # sub-4-byte components (JOINTS_0 as ubyte) also satisfy the SPEC rule.
        stride = int(np.ceil(element / 4) * 4) if target == self.TARGET_ARRAY else None
        assert len(arr) and arr.nbytes == len(arr) * element, (type_, arr.shape, element)
        view = self._view(arr.tobytes(), target=target, byte_stride=stride)
        acc = {"bufferView": view, "componentType": component_type,
               "count": int(len(arr)), "type": type_}
        if normalized:
            acc["normalized"] = True
        if minmax:
            acc["min"] = np.atleast_1d(arr.astype(np.float64).min(axis=0)).tolist()
            acc["max"] = np.atleast_1d(arr.astype(np.float64).max(axis=0)).tolist()
        self.doc["accessors"].append(acc)
        return len(self.doc["accessors"]) - 1

    def node(self, **kw) -> int:
        self.doc["nodes"].append({k: v for k, v in kw.items() if v is not None})
        return len(self.doc["nodes"]) - 1

    def glb_bytes(self) -> bytes:
        binary = bytes(self._bin) + b"\0" * ((-len(self._bin)) % 4)
        self.doc["buffers"][0]["byteLength"] = len(binary)
        head = json.dumps(self.doc, separators=(",", ":"), allow_nan=False).encode()
        head += b" " * ((-len(head)) % 4)
        total = 12 + 8 + len(head) + 8 + len(binary)
        return (b"glTF" + struct.pack("<II", 2, total) +
                struct.pack("<I4s", len(head), b"JSON") + head +
                struct.pack("<I4s", len(binary), b"BIN\0") + binary)


def build_glb(model: dict, motion: dict, *, animation_name="motion",
              with_normals=True, with_uvs=False) -> tuple[bytes, dict]:
    """SMPL-H body model + motion npz (poses/trans/betas) -> GLB bytes."""
    poses = np.asarray(motion["poses"], dtype=np.float64)
    trans = np.asarray(motion["trans"], dtype=np.float64).reshape(-1, 3)
    betas = np.asarray(motion["betas"], dtype=np.float64).reshape(1, -1)
    fps = float(np.asarray(motion.get("mocap_framerate", 30.0)).reshape(-1)[0])
    F = len(poses)
    parents = model["parents"]
    J = len(parents)
    poses = poses.reshape(F, J, 3)             # (T, 52, 3) axis-angle
    assert trans.shape == (F, 3), (trans.shape, F)

    v_shaped, joints, offsets = rest_geometry(model, betas)
    joint_idx, joint_w = skin_influences(model["weights"])
    faces = model["faces"].astype(np.uint32)
    quats = quats_from_matrices(axis_angle_to_matrix(poses))          # (F, J, 4)
    quats = sign_continuous(quats, axis=0)
    root_track = (joints[0][None, :] + trans).astype(np.float32)      # pelvis: rest + anim

    g = GltfBuilder()
    # ---- mesh ---------------------------------------------------------------
    attrs = {
        "POSITION": g.accessor(v_shaped.astype(np.float32), 5126, "VEC3",
                               target=g.TARGET_ARRAY, minmax=True),
        "JOINTS_0": g.accessor(joint_idx.astype(np.uint8), 5121, "VEC4",
                               target=g.TARGET_ARRAY),
        "WEIGHTS_0": g.accessor(joint_w, 5126, "VEC4", target=g.TARGET_ARRAY),
    }
    if with_normals:
        attrs["NORMAL"] = g.accessor(vertex_normals(v_shaped, faces).astype(np.float32),
                                     5126, "VEC3", target=g.TARGET_ARRAY)
    if with_uvs:
        # only meaningful when a UV template (smplh_uv.obj) is available; see fbx path
        raise NotImplementedError("UV authoring is not part of v1")
    index_type, index_dtype = (5125, np.uint32) if len(v_shaped) > 65535 else (5123, np.uint16)
    indices = g.accessor(faces.reshape(-1).astype(index_dtype), index_type, "SCALAR",
                         target=g.TARGET_ELEMENT)
    g.doc["meshes"].append({"name": "SMPL_H", "primitives": [{
        "attributes": attrs, "indices": indices, "mode": 4, "material": 0}]})
    g.doc["materials"].append({
        "name": "SMPL_H_skin",
        "pbrMetallicRoughness": {"baseColorFactor": [0.78, 0.72, 0.66, 1.0],
                                 "metallicFactor": 0.0, "roughnessFactor": 0.85},
        "doubleSided": True,
    })

    # ---- node hierarchy -----------------------------------------------------
    armature = g.node(name="SMPL_H", children=[1])          # node 0
    node_ids = [armature]
    for j in range(J):
        children = [1 + c for c in range(J) if parents[c] == j]
        node_ids.append(g.node(name=JOINT_NAMES[j] if j < len(JOINT_NAMES) else f"joint{j}",
                               translation=offsets[j].astype(np.float32).tolist(),
                               children=children or None))
    mesh_node = g.node(name="SMPL_H_body", mesh=0, skin=0)
    g.doc["scenes"][0]["nodes"] = [armature, mesh_node]

    # ---- skin ---------------------------------------------------------------
    ibm = np.zeros((J, 4, 4), dtype=np.float32)
    for j in range(J):
        ibm[j] = np.eye(4, dtype=np.float32)
        ibm[j][:3, 3] = -joints[j]                          # inverse of T(rest joint)
    ibm_acc = g.accessor(ibm.transpose(0, 2, 1).reshape(J, 16), 5126, "MAT4")
    g.doc["skins"].append({"name": "SMPL_H_skin", "skeleton": 1,
                           "joints": list(range(1, J + 1)),
                           "inverseBindMatrices": ibm_acc})

    # ---- animation ----------------------------------------------------------
    times = (np.arange(F, dtype=np.float64) / fps).astype(np.float32)
    t_acc = g.accessor(times, 5126, "SCALAR", minmax=True)
    samplers, channels = [], []
    for j in range(J):
        out = g.accessor(quats[:, j, :].astype(np.float32), 5126, "VEC4")
        samplers.append({"input": t_acc, "output": out, "interpolation": "LINEAR"})
        channels.append({"sampler": len(samplers) - 1,
                         "target": {"node": node_ids[1 + j], "path": "rotation"}})
    tr = g.accessor(root_track, 5126, "VEC3")
    samplers.append({"input": t_acc, "output": tr, "interpolation": "LINEAR"})
    channels.append({"sampler": len(samplers) - 1,
                     "target": {"node": node_ids[1], "path": "translation"}})
    g.doc["animations"].append({"name": animation_name, "samplers": samplers,
                                "channels": channels})

    blob = g.glb_bytes()
    stats = {"frames": F, "fps": fps, "vertices": len(v_shaped), "triangles": len(faces),
             "joints": J, "glb_bytes": len(blob), "max_influences": int((model["weights"] > 0).sum(1).max())}
    return blob, stats


def convert(npz_path: str, out_path: str, model_path: str | None, *,
            animation_name="motion") -> dict:
    model = (load_body_model(model_path) if model_path
             else synthetic_body_model())
    motion = dict(np.load(npz_path, allow_pickle=True))
    blob, stats = build_glb(model, motion, animation_name=animation_name)
    with open(out_path, "wb") as fh:
        fh.write(blob)
    return stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--npz", required=True)
    ap.add_argument("--model", default=None, help="SMPL-H model.npz (omit with --synthetic)")
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    t0 = time.perf_counter()
    stats = convert(args.npz, args.out, None if args.synthetic else args.model)
    stats["seconds"] = round(time.perf_counter() - t0, 3)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
