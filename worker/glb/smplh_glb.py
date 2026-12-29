"""SMPL-H motion ``.npz`` + SMPL-H body model -> skinned, animated GLB.

Pure numpy + standard library: this module is imported by the Python worker while
it still owns the FlowHMR output arrays, so it must not import torch, Blender,
Node or any glTF library.

Contract (research note ``.scratch/video-to-glb-v1/research/glb-export.md`` §1.3,
§3, §5): one GLB with

- one skinned mesh: 6890 rest vertices, 13776 triangles, smooth normals;
- one skin with 52 joints named ``Pelvis`` … ``R_Thumb3`` (SMPL-H semantic names);
- four skin influences per vertex (``JOINTS_0``/``WEIGHTS_0``), renormalised after
  trimming, with zero-weight padding slots using joint id 0 (ADR 0003);
- one animation named ``motion`` (overridable) at 30 fps: per-joint rotation
  quaternions plus a root (Pelvis) translation track;
- metres, Y-up, no additional rotation (FlowHMR bakes the 180° Y flip into the
  ``.npz``), PBR solid-colour material, no UVs/textures/morph targets;
- byte-identical output for identical input.

The numpy reference for the skinning equation is the glTF one::

    v' = sum_k w_k * (G[joint_k] @ IBM[joint_k]) @ [v, 1]

with ``G`` the animated joint world matrix and ``IBM = T(-J_rest)``.
"""

from __future__ import annotations

import json
import logging
import os
import struct
import tempfile
from pathlib import Path
from typing import Any, Mapping

import numpy as np

LOG = logging.getLogger(__name__)

#: The v1 exporter only supports the SMPL-H topology (22 body + 30 hand joints).
JOINT_COUNT = 52
#: ``JOINTS_0``/``WEIGHTS_0`` carry four influences per vertex; see ADR 0003.
MAX_INFLUENCES = 4
DEFAULT_ANIMATION_NAME = "motion"
DEFAULT_NODE_PREFIX = "SMPL_H"
#: Weight mass lost by the top-4 trim above this value is an error, not a warning.
#: Real SMPL-H weights have up to 8 influences and drop at most 6.407e-3 (vertex
#: 1998), so 1e-2 keeps the trimming bound explicit while accepting the model.
DROPPED_WEIGHT_TOLERANCE = 1e-2
#: Tolerance for ``sum(weights, axis=1) == 1`` in the body model.
WEIGHT_SUM_TOLERANCE = 1e-4
GLB_MAGIC = b"glTF"
GLB_VERSION = 2
GLB_MAX_BYTES = 0xFFFFFFFF

#: SMPL-H joint order; names come from ``FlowHMR/flowhmr/core/export/fbx_utils.py:27``.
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
assert len(JOINT_NAMES) == JOINT_COUNT


# --------------------------------------------------------------------------- errors
class GlbExportError(RuntimeError):
    """Base class for exporter failures; ``code`` is a stable machine-readable id.

    The worker maps ``code`` onto its ``error`` protocol event, so callers never
    have to parse the message.
    """

    code = "glb_export_failed"

    def __init__(self, message: str, *, code: str | None = None,
                 details: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.details: dict[str, Any] = dict(details or {})

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), **self.details}


class BodyModelMissingError(GlbExportError):
    """The SMPL-H ``model.npz`` (MANO licence) is not on disk."""

    code = "body_model_missing"


class BodyModelInvalidError(GlbExportError):
    """The body model exists but is not a usable SMPL-H model."""

    code = "body_model_invalid"


class UnsupportedJointCountError(BodyModelInvalidError):
    """The body model is not SMPL-H 52 joints (v1 rejects SMPL-X 55, etc.)."""

    code = "unsupported_joint_count"


class MotionInvalidError(GlbExportError):
    """``motion.npz`` is missing keys, has the wrong shapes, or non-finite values."""

    code = "motion_invalid"


class SkinWeightsError(GlbExportError):
    """Skin weights cannot be expressed with four influences without visible loss."""

    code = "skin_weights_invalid"


# ------------------------------------------------------------------- body model
_MODEL_KEYS = ("v_template", "shapedirs", "J_regressor", "weights", "kintree_table")


def _dense(value: Any, key: str) -> np.ndarray:
    """Return a dense float64 array from a numpy value, sparse matrix or pickled object."""
    if isinstance(value, np.ndarray) and value.dtype == object and value.shape == ():
        value = value.item()
    # The official MANO ``model.npz`` may pickle scipy sparse matrices; smplx's
    # ``to_np`` densifies them the same way.
    if hasattr(value, "toarray"):
        value = value.toarray()
    elif hasattr(value, "todense"):
        value = np.asarray(value.todense())
    try:
        return np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError) as exc:  # pragma: no cover - defensive
        raise BodyModelInvalidError(
            f"body model array {key!r} is not numeric: {exc}", details={"field": key}) from exc


def _read_npz(path: Path) -> dict[str, Any]:
    """Load the raw arrays an SMPL-H ``model.npz`` must provide (no validation)."""
    try:
        with np.load(path, allow_pickle=True) as src:
            files = set(src.files)
            faces_key = "f" if "f" in files else ("faces" if "faces" in files else None)
            if faces_key is None:
                raise BodyModelInvalidError(
                    f"{path.name}: missing face array ('f' or 'faces')",
                    details={"source": str(path)})
            missing = [key for key in _MODEL_KEYS if key not in files]
            if missing:
                raise BodyModelInvalidError(
                    f"{path.name}: missing array(s): {', '.join(missing)}",
                    details={"source": str(path), "missing": missing})
            raw = {key: src[key] for key in _MODEL_KEYS}
            raw["faces"] = src[faces_key]
            return raw
    except GlbExportError:
        raise
    except Exception as exc:
        raise BodyModelInvalidError(
            f"cannot read SMPL-H body model {path}: {exc}", details={"source": str(path)}) from exc


def load_body_model(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Read and validate ``smplh/neutral/model.npz``; raise a coded error otherwise."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise BodyModelMissingError(
            f"SMPL-H body model not found: {source}",
            details={"source": str(source)},
        )
    return validated_body_model(_read_npz(source), source=str(source))


def _validate_faces(value: Any, vertex_count: int, source: str) -> np.ndarray:
    if value is None:
        raise BodyModelInvalidError(
            f"{source}: missing face array ('f' or 'faces')", details={"field": "faces"})
    faces = np.asarray(value)
    if faces.dtype == object:
        faces = np.asarray(_dense(value, "faces"))
    if faces.ndim != 2 or faces.shape[1] != 3 or faces.shape[0] == 0:
        raise BodyModelInvalidError(
            f"{source}: faces must have shape (F, 3) with F > 0, got {faces.shape}",
            details={"field": "faces"})
    if faces.dtype.kind not in "iu":
        if faces.dtype.kind == "f" and np.all(np.equal(np.mod(faces, 1), 0)):
            faces = faces.astype(np.int64)
        else:
            raise BodyModelInvalidError(
                f"{source}: faces must be integers, got dtype {faces.dtype}",
                details={"field": "faces"})
    faces = faces.astype(np.int64, copy=False)
    if faces.min() < 0 or faces.max() >= vertex_count:
        raise BodyModelInvalidError(
            f"{source}: face indices must be in [0, {vertex_count}), got "
            f"[{int(faces.min())}, {int(faces.max())}]",
            details={"field": "faces"})
    return faces.astype(np.int32, copy=False)


def _validate_kintree(value: Any, joint_count: int, source: str) -> np.ndarray:
    tree = np.asarray(value)
    if tree.dtype == object:
        tree = np.asarray(_dense(value, "kintree_table"))
    if tree.ndim != 2 or tree.shape[0] != 2 or tree.shape[1] != joint_count:
        raise BodyModelInvalidError(
            f"{source}: kintree_table must have shape (2, {joint_count}), got {tree.shape}",
            details={"field": "kintree_table"})
    if tree.dtype.kind == "f" and not np.all(np.equal(np.mod(tree, 1), 0)):
        raise BodyModelInvalidError(
            f"{source}: kintree_table must be integers", details={"field": "kintree_table"})
    if tree.dtype.kind not in "iu":
        tree = tree.astype(np.int64)
    ids = tree[1].astype(np.int64)
    if not np.array_equal(ids, np.arange(joint_count)):
        raise BodyModelInvalidError(
            f"{source}: kintree_table row 1 must be 0..{joint_count - 1}",
            details={"field": "kintree_table"})
    # uint32 models use 4294967295 (u32 -1) or 0 as the root sentinel.
    parents = tree[0].astype(np.int64)
    parents[0] = -1
    if np.any(parents[1:] < 0) or np.any(parents[1:] >= np.arange(1, joint_count)):
        bad = int(np.flatnonzero((parents[1:] < 0) | (parents[1:] >= np.arange(1, joint_count)))[0])
        raise BodyModelInvalidError(
            f"{source}: joint {bad + 1} has invalid parent {int(parents[bad + 1])}; "
            f"parents must reference an earlier joint",
            details={"field": "kintree_table", "joint": bad + 1})
    return parents


def validated_body_model(arrays: Mapping[str, Any], *,
                         source: str = "<in-memory>") -> dict[str, Any]:
    """Validate SMPL-H arrays and return a normalised ``dict`` of float64 arrays.

    Accepts either a freshly loaded ``model.npz`` (keys ``v_template /
    shapedirs / J_regressor / weights / kintree_table / f``) or the output of a
    previous :func:`validated_body_model` call (``faces`` / ``parents``).
    """
    def fail(message: str, **details: Any) -> "BodyModelInvalidError":
        return BodyModelInvalidError(f"{source}: {message}", details=details)

    missing = [key for key in _MODEL_KEYS if key not in arrays and key != "kintree_table"]
    if missing:
        raise fail(f"missing array(s): {', '.join(missing)}", missing=missing)
    if "kintree_table" not in arrays and "parents" not in arrays:
        raise fail("missing body model kintree_table/parents", missing=["kintree_table"])

    v_template = _dense(arrays["v_template"], "v_template")
    if v_template.ndim != 2 or v_template.shape[1] != 3 or v_template.shape[0] == 0:
        raise fail(f"v_template must have shape (V, 3), got {v_template.shape}", field="v_template")
    vertex_count = int(v_template.shape[0])
    if not np.isfinite(v_template).all():
        raise fail("v_template contains NaN/Inf", field="v_template")

    shapedirs = _dense(arrays["shapedirs"], "shapedirs")
    if shapedirs.ndim != 3 or shapedirs.shape[:2] != (vertex_count, 3) or shapedirs.shape[2] < 1:
        raise fail(
            f"shapedirs must have shape ({vertex_count}, 3, N) with N >= 1, "
            f"got {shapedirs.shape}", field="shapedirs")
    if not np.isfinite(shapedirs).all():
        raise fail("shapedirs contains NaN/Inf", field="shapedirs")

    j_regressor = _dense(arrays["J_regressor"], "J_regressor")
    if j_regressor.ndim != 2 or j_regressor.shape[1] != vertex_count or j_regressor.shape[0] == 0:
        raise fail(
            f"J_regressor must have shape (J, {vertex_count}), got {j_regressor.shape}",
            field="J_regressor")
    joint_count = int(j_regressor.shape[0])
    if joint_count != JOINT_COUNT:
        raise UnsupportedJointCountError(
            f"{source}: expected SMPL-H with {JOINT_COUNT} joints, got {joint_count}",
            details={"joint_count": joint_count})
    if not np.isfinite(j_regressor).all():
        raise fail("J_regressor contains NaN/Inf", field="J_regressor")

    weights = _dense(arrays["weights"], "weights")
    if weights.shape != (vertex_count, joint_count):
        raise fail(
            f"weights must have shape ({vertex_count}, {joint_count}), got {weights.shape}",
            field="weights")
    if not np.isfinite(weights).all():
        raise fail("weights contain NaN/Inf", field="weights")
    if (weights < -1e-6).any():
        raise fail(f"weights contain values < -1e-6 (min {float(weights.min()):.3e})",
                   field="weights")
    weights = np.clip(weights, 0.0, None)
    row_sums = weights.sum(axis=1)
    if (row_sums <= 0).any():
        bad = int(np.flatnonzero(row_sums <= 0)[0])
        raise fail(f"vertex {bad} has zero total skin weight", field="weights", vertex=bad)
    if not np.allclose(row_sums, 1.0, atol=WEIGHT_SUM_TOLERANCE):
        bad = int(np.argmax(np.abs(row_sums - 1.0)))
        raise fail(
            f"weights rows must sum to 1 (vertex {bad} sums to {float(row_sums[bad]):.6f})",
            field="weights", vertex=bad)

    faces = _validate_faces(arrays.get("faces", arrays.get("f")), vertex_count, source)
    tree = arrays.get("kintree_table", arrays.get("parents"))
    if "parents" in arrays and "kintree_table" not in arrays:
        parents = np.asarray(arrays["parents"], dtype=np.int64).reshape(-1)
        if parents.size != joint_count or parents[0] != -1 or not np.all(
                (parents[1:] >= 0) & (parents[1:] < np.arange(1, joint_count))):
            raise fail("parents must be a valid SMPL-H parent list", field="kintree_table")
    else:
        parents = _validate_kintree(tree, joint_count, source)

    return {
        "v_template": v_template,
        "shapedirs": shapedirs,
        "J_regressor": j_regressor,
        "weights": weights,
        "faces": faces,
        "parents": parents,
        "vertex_count": vertex_count,
        "joint_count": joint_count,
        "source": source,
    }


# ---------------------------------------------------------------------- motion
def _finite(name: str, array: np.ndarray) -> None:
    if not np.isfinite(array).all():
        bad = int(np.argwhere(~np.isfinite(array))[0][0])
        raise MotionInvalidError(
            f"motion array {name!r} contains NaN/Inf (first at index {bad})",
            details={"field": name, "index": bad})


def _as_float_array(value: Any, name: str) -> np.ndarray:
    try:
        array = np.asarray(value)
    except (TypeError, ValueError) as exc:  # pragma: no cover - defensive
        raise MotionInvalidError(f"motion array {name!r} is not numeric: {exc}") from exc
    if array.dtype.kind not in "iuf":
        raise MotionInvalidError(
            f"motion array {name!r} must be numeric, got dtype {array.dtype}",
            details={"field": name})
    return array.astype(np.float64, copy=False)


def validated_motion(motion: Mapping[str, Any], *,
                     joint_count: int = JOINT_COUNT) -> dict[str, Any]:
    """Validate a FlowHMR ``motion.npz`` payload and normalise it to float64."""
    missing = [key for key in ("poses", "trans", "betas") if key not in motion]
    if missing:
        raise MotionInvalidError(
            f"motion npz is missing key(s): {', '.join(missing)}", details={"missing": missing})

    poses = _as_float_array(motion["poses"], "poses")
    if poses.ndim == 2 and poses.shape[1] == joint_count * 3:
        poses = poses.reshape(poses.shape[0], joint_count, 3)
    elif poses.ndim == 1 and poses.size == joint_count * 3:
        poses = poses.reshape(1, joint_count, 3)
    if poses.ndim != 3 or poses.shape[1:] != (joint_count, 3):
        raise MotionInvalidError(
            f"poses must have shape (T, {joint_count * 3}) or (T, {joint_count}, 3), "
            f"got {poses.shape}", details={"field": "poses", "joint_count": joint_count})
    frames = int(poses.shape[0])
    if frames < 1:
        raise MotionInvalidError("poses must contain at least one frame", details={"field": "poses"})
    _finite("poses", poses)

    trans = _as_float_array(motion["trans"], "trans").reshape(-1)
    if trans.size != frames * 3:
        raise MotionInvalidError(
            f"trans must have shape ({frames}, 3), got {np.shape(motion['trans'])}",
            details={"field": "trans", "frames": frames})
    trans = trans.reshape(frames, 3)
    _finite("trans", trans)

    betas = _as_float_array(motion["betas"], "betas")
    if betas.ndim > 2 or (betas.ndim == 2 and betas.shape[0] != 1):
        raise MotionInvalidError(
            f"betas must be constant shape (16,) or (1, 16), got {betas.shape}",
            details={"field": "betas"})
    betas = betas.reshape(-1)
    if betas.size == 0:
        raise MotionInvalidError("betas is empty", details={"field": "betas"})
    _finite("betas", betas)

    fps = 30.0
    if "mocap_framerate" in motion:
        raw = np.asarray(motion["mocap_framerate"]).reshape(-1)
        if raw.size != 1:
            raise MotionInvalidError(
                f"mocap_framerate must be a scalar, got shape {np.shape(motion['mocap_framerate'])}",
                details={"field": "mocap_framerate"})
        try:
            fps = float(raw[0])
        except (TypeError, ValueError) as exc:
            raise MotionInvalidError(
                f"mocap_framerate is not a number: {raw[0]!r}") from exc
        if not np.isfinite(fps) or fps <= 0:
            raise MotionInvalidError(
                f"mocap_framerate must be finite and > 0, got {fps}",
                details={"field": "mocap_framerate"})
        if abs(fps - 30.0) > 1e-9:
            LOG.info("motion fps is %s (FlowHMR only produces 30 fps)", fps)

    if "num_frames" in motion:
        raw = np.asarray(motion["num_frames"]).reshape(-1)
        if raw.size != 1 or not np.isfinite(raw[0]) or int(raw[0]) != frames:
            raise MotionInvalidError(
                f"num_frames={raw.tolist()} disagrees with poses ({frames} frames)",
                details={"field": "num_frames", "frames": frames})

    return {"poses": poses, "trans": trans, "betas": betas,
            "fps": fps, "frames": frames, "joint_count": joint_count}


# ------------------------------------------------------------------------ math
def axis_angle_to_matrix(axis_angle: np.ndarray) -> np.ndarray:
    """Rodrigues: ``(..., 3)`` axis-angle -> ``(..., 3, 3)`` rotation matrices."""
    aa = np.asarray(axis_angle, dtype=np.float64)
    theta = np.linalg.norm(aa, axis=-1, keepdims=True)
    k = aa / np.maximum(theta, 1e-12)
    cross = np.zeros(aa.shape[:-1] + (3, 3), dtype=np.float64)
    cross[..., 0, 1] = -k[..., 2]
    cross[..., 0, 2] = k[..., 1]
    cross[..., 1, 0] = k[..., 2]
    cross[..., 1, 2] = -k[..., 0]
    cross[..., 2, 0] = -k[..., 1]
    cross[..., 2, 1] = k[..., 0]
    sin = np.sin(theta)[..., None]
    cos = np.cos(theta)[..., None]
    return np.eye(3) + sin * cross + (1.0 - cos) * (cross @ cross)


def matrices_to_quaternions(matrices: np.ndarray) -> np.ndarray:
    """``(..., 3, 3)`` rotation matrices -> ``(..., 4)`` unit quaternions ``(x, y, z, w)``."""
    rotations = np.asarray(matrices, dtype=np.float64)
    shape = rotations.shape[:-2]
    flat = np.ascontiguousarray(rotations.reshape(-1, 3, 3))
    count = flat.shape[0]
    quats = np.empty((count, 4), dtype=np.float64)
    if count:
        trace = flat[:, 0, 0] + flat[:, 1, 1] + flat[:, 2, 2]
        case0 = trace > 0.0
        rest = ~case0
        case1 = rest & (flat[:, 0, 0] > flat[:, 1, 1]) & (flat[:, 0, 0] > flat[:, 2, 2])
        case2 = rest & ~case1 & (flat[:, 1, 1] > flat[:, 2, 2])
        case3 = rest & ~case1 & ~case2
        with np.errstate(invalid="ignore", divide="ignore"):
            if case0.any():
                r = flat[case0]
                s = np.sqrt(trace[case0] + 1.0) * 2.0
                quats[case0] = np.stack([
                    (r[:, 2, 1] - r[:, 1, 2]) / s,
                    (r[:, 0, 2] - r[:, 2, 0]) / s,
                    (r[:, 1, 0] - r[:, 0, 1]) / s,
                    0.25 * s,
                ], axis=1)
            if case1.any():
                r = flat[case1]
                s = np.sqrt(1.0 + r[:, 0, 0] - r[:, 1, 1] - r[:, 2, 2]) * 2.0
                quats[case1] = np.stack([
                    0.25 * s,
                    (r[:, 0, 1] + r[:, 1, 0]) / s,
                    (r[:, 0, 2] + r[:, 2, 0]) / s,
                    (r[:, 2, 1] - r[:, 1, 2]) / s,
                ], axis=1)
            if case2.any():
                r = flat[case2]
                s = np.sqrt(1.0 + r[:, 1, 1] - r[:, 0, 0] - r[:, 2, 2]) * 2.0
                quats[case2] = np.stack([
                    (r[:, 0, 1] + r[:, 1, 0]) / s,
                    0.25 * s,
                    (r[:, 1, 2] + r[:, 2, 1]) / s,
                    (r[:, 0, 2] - r[:, 2, 0]) / s,
                ], axis=1)
            if case3.any():
                r = flat[case3]
                s = np.sqrt(1.0 + r[:, 2, 2] - r[:, 0, 0] - r[:, 1, 1]) * 2.0
                quats[case3] = np.stack([
                    (r[:, 0, 2] + r[:, 2, 0]) / s,
                    (r[:, 1, 2] + r[:, 2, 1]) / s,
                    0.25 * s,
                    (r[:, 1, 0] - r[:, 0, 1]) / s,
                ], axis=1)
    norms = np.linalg.norm(quats, axis=1, keepdims=True)
    quats = quats / np.where(norms > 0.0, norms, 1.0)
    return quats.reshape(shape + (4,))


def sign_continuous(quaternions: np.ndarray, axis: int = 0) -> np.ndarray:
    """Flip ``q`` to ``-q`` along ``axis`` so consecutive keys interpolate the short arc."""
    quats = np.array(quaternions, dtype=np.float64, copy=True)
    if quats.shape[axis] < 2:
        return quats
    # Take consecutive pairs without materialising a shifted copy per step.
    for index in range(1, quats.shape[axis]):
        move = [slice(None)] * quats.ndim
        move[axis] = index
        previous = list(move)
        previous[axis] = index - 1
        current = quats[tuple(move)]
        flip = np.sum(quats[tuple(previous)] * current, axis=-1) < 0.0
        quats[tuple(move)] = np.where(flip[..., None], -current, current)
    return quats


# -------------------------------------------------------------------- geometry
def rest_geometry(model: Mapping[str, Any], betas: np.ndarray):
    """Rest (bind-pose) mesh, joints and per-joint offsets for one body shape.

    Returns ``(v_shaped, joints, offsets)`` where ``joints`` are absolute rest
    joint positions and ``offsets[j] = joints[j] - joints[parents[j]]``.

    ``model`` may be a raw ``model.npz`` payload (validated here) or the dict
    returned by :func:`validated_body_model` / :func:`load_body_model`.
    """
    if "joint_count" in model and "parents" in model:
        body = model
    else:
        body = validated_body_model(model, source=str(model.get("source", "<in-memory>")))
    betas = np.asarray(betas, dtype=np.float64).reshape(-1)
    shapedirs = body["shapedirs"]
    count = min(betas.size, shapedirs.shape[2])
    v_shaped = body["v_template"] + np.einsum(
        "l,mkl->mk", betas[:count], shapedirs[:, :, :count])
    joints = body["J_regressor"] @ v_shaped
    offsets = joints.copy()
    offsets[1:] -= joints[body["parents"][1:]]
    return v_shaped, joints, offsets


def vertex_normals(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Area-weighted smooth vertex normals of the rest mesh."""
    verts = np.asarray(vertices, dtype=np.float64)
    faces = np.asarray(faces, dtype=np.int64)
    normals = np.zeros_like(verts)
    tri = verts[faces]
    face_normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    for corner in range(3):
        np.add.at(normals, faces[:, corner], face_normals)
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    fallback = np.tile(np.array([0.0, 1.0, 0.0]), (len(normals), 1))
    return np.divide(normals, length, out=fallback, where=length > 1e-12)


def skin_influences(weights: np.ndarray, *,
                    max_influences: int = MAX_INFLUENCES) -> tuple[np.ndarray, np.ndarray, dict]:
    """``(V, J)`` weights -> top-``max_influences`` joint ids, normalised weights, stats.

    Weights beyond ``max_influences`` are dropped and the kept weights are
    renormalised; losing more than :data:`DROPPED_WEIGHT_TOLERANCE` is an error.
    Padding slots (zero weight after the trim/float32 cast) use joint id ``0`` so
    the Khronos validator does not emit ``ACCESSOR_JOINTS_USED_ZERO_WEIGHT``.
    """
    weight = np.clip(np.asarray(weights, dtype=np.float64), 0.0, None)
    if weight.ndim != 2:
        raise SkinWeightsError(f"weights must be 2-D, got shape {weight.shape}")
    per_vertex_sums = weight.sum(axis=1)
    if (per_vertex_sums <= 0.0).any():
        bad = int(np.flatnonzero(per_vertex_sums <= 0.0)[0])
        raise SkinWeightsError(
            f"vertex {bad} has zero total skin weight", details={"vertex": bad})
    observed = int((weight > 0.0).sum(axis=1).max())
    order = np.argsort(-weight, axis=1, kind="stable")[:, :max_influences]
    carried = np.take_along_axis(weight, order, axis=1)
    kept_sums = carried.sum(axis=1)
    dropped = np.maximum(per_vertex_sums - kept_sums, 0.0)
    max_dropped = float(dropped.max())
    if max_dropped > DROPPED_WEIGHT_TOLERANCE:
        bad = int(np.argmax(dropped))
        raise SkinWeightsError(
            f"top-{max_influences} skin weights drop up to {max_dropped:.3e} of the "
            f"weight mass (vertex {bad}); refusing to export",
            details={"max_dropped_mass": max_dropped, "vertex": bad})
    if max_dropped > 1e-9:
        LOG.warning("top-%d skin weights drop up to %.3e of the weight mass",
                    max_influences, max_dropped)
    if int(order.max(initial=0)) > 255:
        raise SkinWeightsError(
            f"joint index {int(order.max())} does not fit JOINTS_0 as UNSIGNED_BYTE")
    joints = order.astype(np.uint8)
    normalised = (carried / kept_sums[:, None]).astype(np.float32)
    joints[normalised == 0.0] = 0
    return joints, normalised, {"max_influences_per_vertex": observed,
                                "dropped_weight_mass": max_dropped}


# ----------------------------------------------------------------- glTF writer
class GltfBuilder:
    """Minimal glTF 2.0 / GLB container writer (one buffer, no textures)."""

    COMPONENT_SIZE = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4}
    TYPE_COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4,
                       "MAT2": 4, "MAT3": 9, "MAT4": 16}
    TARGET_ARRAY = 34962
    TARGET_ELEMENT = 34963

    def __init__(self) -> None:
        self.doc: dict[str, Any] = {
            "asset": {"version": "2.0", "generator": "mocap_studio"},
            "scene": 0,
            "scenes": [{"nodes": []}],
            "nodes": [],
            "meshes": [],
            "skins": [],
            "materials": [],
            "animations": [],
            "bufferViews": [],
            "accessors": [],
            "buffers": [{"byteLength": 0}],
        }
        self._bin = bytearray()

    def _view(self, payload: bytes, target: int | None = None,
              byte_stride: int | None = None) -> int:
        while len(self._bin) % 4:
            self._bin.append(0)
        view: dict[str, Any] = {
            "buffer": 0,
            "byteOffset": len(self._bin),
            "byteLength": len(payload),
        }
        if target is not None:
            view["target"] = target
        if byte_stride is not None:
            view["byteStride"] = byte_stride
        self.doc["bufferViews"].append(view)
        self._bin += payload
        return len(self.doc["bufferViews"]) - 1

    def accessor(self, values: np.ndarray, component_type: int, type_name: str, *,
                 target: int | None = None, minmax: bool = False,
                 normalized: bool = False) -> int:
        array = np.ascontiguousarray(values)
        component_size = self.COMPONENT_SIZE[component_type]
        components = self.TYPE_COMPONENTS[type_name]
        element_size = component_size * components
        if array.dtype.itemsize != component_size or array.ndim == 0:
            raise GlbExportError(
                f"accessor dtype {array.dtype} does not match componentType "
                f"{component_type} for {type_name}")
        if array.size and array.nbytes != array.size * component_size:
            raise GlbExportError("accessor array is not contiguous")
        # Vertex attributes must be 4-byte aligned; declare the stride so sub-4-byte
        # components (JOINTS_0 as unsigned byte) satisfy the spec as well.
        stride = int(np.ceil(element_size / 4.0) * 4) if target == self.TARGET_ARRAY else None
        view = self._view(array.tobytes(), target=target, byte_stride=stride)
        accessor: dict[str, Any] = {
            "bufferView": view,
            "componentType": component_type,
            "count": int(array.shape[0]),
            "type": type_name,
        }
        if normalized:
            accessor["normalized"] = True
        if minmax:
            flat = array.astype(np.float64).reshape(array.shape[0], -1)
            accessor["min"] = np.atleast_1d(flat.min(axis=0)).tolist()
            accessor["max"] = np.atleast_1d(flat.max(axis=0)).tolist()
        self.doc["accessors"].append(accessor)
        return len(self.doc["accessors"]) - 1

    def node(self, **kwargs: Any) -> int:
        self.doc["nodes"].append({key: value for key, value in kwargs.items() if value is not None})
        return len(self.doc["nodes"]) - 1

    def glb_bytes(self) -> bytes:
        binary = bytes(self._bin) + b"\0" * ((-len(self._bin)) % 4)
        self.doc["buffers"][0]["byteLength"] = len(binary)
        header = json.dumps(self.doc, separators=(",", ":"), allow_nan=False).encode("utf-8")
        header += b" " * ((-len(header)) % 4)
        total = 12 + 8 + len(header) + 8 + len(binary)
        if total > GLB_MAX_BYTES:
            raise GlbExportError(
                f"GLB would be {total} bytes, above the 4 GiB glTF limit",
                details={"glb_bytes": total})
        return (GLB_MAGIC + struct.pack("<II", GLB_VERSION, total) +
                struct.pack("<I4s", len(header), b"JSON") + header +
                struct.pack("<I4s", len(binary), b"BIN\0") + binary)


# ------------------------------------------------------------------- exporter
def build_glb(model: Mapping[str, Any], motion: Mapping[str, Any], *,
              animation_name: str = DEFAULT_ANIMATION_NAME,
              node_prefix: str = DEFAULT_NODE_PREFIX,
              inplace: bool = False,
              with_normals: bool = True) -> tuple[bytes, dict[str, Any]]:
    """SMPL-H body model + motion payload -> ``(glb_bytes, stats)``.

    Args:
        model: SMPL-H arrays, either freshly loaded from ``model.npz`` (validated
            here) or the dict returned by :func:`load_body_model`.
        motion: ``dict`` with ``poses``, ``trans``, optional ``betas`` and
            ``mocap_framerate`` — exactly the keys FlowHMR writes to ``motion.npz``.
        animation_name: glTF animation name (default ``"motion"``).
        node_prefix: prefix for the armature/mesh/skin names (default ``"SMPL_H"``).
        inplace: freeze the root XZ translation (keep the Y height) for an
            in-place animation; mirrors ``npz_to_bvh.py --inplace``.
        with_normals: export smooth vertex normals (kept for --no-normals later).
    """
    if not isinstance(animation_name, str) or not animation_name:
        raise GlbExportError("animation_name must be a non-empty string")
    if not isinstance(node_prefix, str) or not node_prefix:
        raise GlbExportError("node_prefix must be a non-empty string")

    body = validated_body_model(model, source=str(model.get("source", "<in-memory>")))
    clip = validated_motion(motion, joint_count=body["joint_count"])
    parents = body["parents"]
    joint_count = body["joint_count"]
    frames = clip["frames"]
    fps = clip["fps"]
    trans = clip["trans"]
    if inplace:
        trans = np.array(trans, copy=True)
        trans[:, [0, 2]] = trans[0, [0, 2]]

    v_shaped, joints, offsets = rest_geometry(body, clip["betas"])
    joint_index, joint_weight, skin_stats = skin_influences(body["weights"])
    faces = body["faces"].astype(np.uint32)
    quats = sign_continuous(matrices_to_quaternions(
        axis_angle_to_matrix(clip["poses"]).reshape(frames * joint_count, 3, 3)
    ).reshape(frames, joint_count, 4), axis=0)
    root_track = (joints[0][None, :] + trans).astype(np.float32)

    builder = GltfBuilder()
    attributes: dict[str, int] = {
        "POSITION": builder.accessor(v_shaped.astype(np.float32), 5126, "VEC3",
                                     target=builder.TARGET_ARRAY, minmax=True),
        "JOINTS_0": builder.accessor(joint_index, 5121, "VEC4", target=builder.TARGET_ARRAY),
        "WEIGHTS_0": builder.accessor(joint_weight, 5126, "VEC4", target=builder.TARGET_ARRAY),
    }
    if with_normals:
        attributes["NORMAL"] = builder.accessor(
            vertex_normals(v_shaped, faces).astype(np.float32), 5126, "VEC3",
            target=builder.TARGET_ARRAY)
    index_type, index_dtype = (
        (5125, np.uint32) if body["vertex_count"] > 0xFFFF else (5123, np.uint16))
    indices = builder.accessor(faces.reshape(-1).astype(index_dtype), index_type, "SCALAR",
                               target=builder.TARGET_ELEMENT)
    builder.doc["meshes"].append({"name": node_prefix, "primitives": [{
        "attributes": attributes, "indices": indices, "mode": 4, "material": 0}]})
    builder.doc["materials"].append({
        "name": f"{node_prefix}_skin",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.78, 0.72, 0.66, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.85,
        },
        "doubleSided": True,
    })

    armature = builder.node(name=node_prefix, children=[1])
    joint_nodes = [armature]
    for joint in range(joint_count):
        children = [1 + child for child in range(joint_count) if parents[child] == joint]
        joint_nodes.append(builder.node(
            name=JOINT_NAMES[joint] if joint < len(JOINT_NAMES) else f"joint{joint}",
            translation=offsets[joint].astype(np.float32).tolist(),
            children=children or None,
        ))
    mesh_node = builder.node(name=f"{node_prefix}_body", mesh=0, skin=0)
    builder.doc["scenes"][0]["nodes"] = [armature, mesh_node]

    inverse_bind = np.zeros((joint_count, 4, 4), dtype=np.float32)
    for joint in range(joint_count):
        inverse_bind[joint] = np.eye(4, dtype=np.float32)
        inverse_bind[joint][:3, 3] = -joints[joint]
    ibm_accessor = builder.accessor(
        inverse_bind.transpose(0, 2, 1).reshape(joint_count, 16), 5126, "MAT4")
    builder.doc["skins"].append({
        "name": f"{node_prefix}_skin",
        "skeleton": 1,
        "joints": list(range(1, joint_count + 1)),
        "inverseBindMatrices": ibm_accessor,
    })

    times = (np.arange(frames, dtype=np.float64) / fps).astype(np.float32)
    time_accessor = builder.accessor(times, 5126, "SCALAR", minmax=True)
    samplers: list[dict[str, Any]] = []
    channels: list[dict[str, Any]] = []
    for joint in range(joint_count):
        output = builder.accessor(quats[:, joint, :].astype(np.float32), 5126, "VEC4")
        samplers.append({"input": time_accessor, "output": output, "interpolation": "LINEAR"})
        channels.append({"sampler": len(samplers) - 1,
                         "target": {"node": joint_nodes[1 + joint], "path": "rotation"}})
    translation_accessor = builder.accessor(root_track, 5126, "VEC3")
    samplers.append({"input": time_accessor, "output": translation_accessor,
                     "interpolation": "LINEAR"})
    channels.append({"sampler": len(samplers) - 1,
                     "target": {"node": joint_nodes[1], "path": "translation"}})
    builder.doc["animations"].append({
        "name": animation_name, "samplers": samplers, "channels": channels})

    blob = builder.glb_bytes()
    json_length = struct.unpack_from("<I", blob, 12)[0]
    stats: dict[str, Any] = {
        "frames": frames,
        "fps": fps,
        "duration_seconds": (frames - 1) / fps,
        "vertices": body["vertex_count"],
        "triangles": int(faces.shape[0]),
        "joints": joint_count,
        "glb_bytes": len(blob),
        "json_bytes": json_length,
        "bin_bytes": len(blob) - 28 - json_length,
        "max_influences": skin_stats["max_influences_per_vertex"],
        "dropped_weight_mass": skin_stats["dropped_weight_mass"],
        "animation": animation_name,
        "node_prefix": node_prefix,
        "inplace": bool(inplace),
    }
    return blob, stats


def _load_motion_npz(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise MotionInvalidError(f"motion npz not found: {path}",
                                 code="motion_missing", details={"source": str(path)})
    try:
        with np.load(path, allow_pickle=True) as src:
            return {key: src[key] for key in src.files}
    except GlbExportError:
        raise
    except Exception as exc:
        raise MotionInvalidError(f"cannot read motion npz {path}: {exc}",
                                 details={"source": str(path)}) from exc


def _load_raw_body_model(path: Path) -> dict[str, Any]:
    """Like :func:`load_body_model` but without validating (``build_glb`` does it)."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise BodyModelMissingError(
            f"SMPL-H body model not found: {source}", details={"source": str(source)})
    arrays = _read_npz(source)
    arrays["source"] = str(source)
    return arrays


def _atomic_write(path: Path, payload: bytes) -> None:
    directory = path.parent if str(path.parent) else Path(".")
    if not directory.is_dir():
        raise GlbExportError(f"output directory does not exist: {directory}",
                             code="write_failed", details={"directory": str(directory)})
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def export_npz_to_glb(npz_path: str | os.PathLike[str],
                      model_path: str | os.PathLike[str],
                      out_path: str | os.PathLike[str], *,
                      animation_name: str = DEFAULT_ANIMATION_NAME,
                      node_prefix: str = DEFAULT_NODE_PREFIX,
                      inplace: bool = False,
                      with_normals: bool = True) -> dict[str, Any]:
    """FlowHMR ``motion.npz`` + SMPL-H ``model.npz`` -> ``.glb`` written atomically."""
    source_npz = Path(npz_path).expanduser()
    target = Path(out_path).expanduser()
    body = _load_raw_body_model(Path(model_path))
    clip = _load_motion_npz(source_npz)
    blob, stats = build_glb(body, clip, animation_name=animation_name,
                            node_prefix=node_prefix, inplace=inplace,
                            with_normals=with_normals)
    try:
        _atomic_write(target, blob)
    except OSError as exc:
        raise GlbExportError(f"cannot write {target}: {exc}", code="write_failed",
                             details={"out": str(target)}) from exc
    stats.update({"npz": str(source_npz), "model": str(Path(model_path)), "out": str(target)})
    return stats
