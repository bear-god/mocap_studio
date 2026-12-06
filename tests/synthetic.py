"""Synthetic SMPL-H-shaped fixtures for CI (no licensed body model required).

The arrays have the exact shapes and invariants of ``smplh/neutral/model.npz``
(6890 vertices, 13776 triangles, 52 joints, ``kintree_table`` with a uint32 root
sentinel, four skin influences per vertex), so the exporter and its tests can run
without the MANO-licensed file.  The "body" is a random point cloud: numeric
checks are meaningful, visual shape checks are not.
"""

from __future__ import annotations

import numpy as np

JOINT_COUNT = 52
VERTEX_COUNT = 6890
TRIANGLE_COUNT = 13776

# SMPL-H kinematic tree: 22 body joints + 5 fingers x 3 bones x 2 hands.
_BODY_PARENTS = [-1, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 9, 12, 13, 14, 16, 17, 18, 19]
_HAND_PARENTS = []
for _side in (0, 1):
    _wrist = 20 + _side
    for _finger in range(5):
        _first = 22 + 15 * _side + 3 * _finger
        _HAND_PARENTS += [_wrist, _first, _first + 1]
PARENTS = np.asarray(_BODY_PARENTS + _HAND_PARENTS, dtype=np.int64)
assert PARENTS.shape == (JOINT_COUNT,)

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


def kintree_table() -> np.ndarray:
    """The real file stores ``(2, 52)`` unsigned; row 0 uses ``2**32 - 1`` for the root."""
    table = np.zeros((2, JOINT_COUNT), dtype=np.uint32)
    table[0] = PARENTS.astype(np.uint32)
    table[0, 0] = 2 ** 32 - 1
    table[1] = np.arange(JOINT_COUNT, dtype=np.uint32)
    return table


def synthetic_body_model(*, betas: int = 16, seed: int = 1,
                         influences: int = 4) -> dict[str, np.ndarray]:
    """Raw ``model.npz``-style arrays with the SMPL-H shapes."""
    rng = np.random.default_rng(seed)
    weights = np.zeros((VERTEX_COUNT, JOINT_COUNT), dtype=np.float64)
    for vertex in range(VERTEX_COUNT):
        joints = rng.choice(JOINT_COUNT, influences, replace=False)
        values = rng.random(influences)
        weights[vertex, joints] = values / values.sum()

    j_regressor = np.zeros((JOINT_COUNT, VERTEX_COUNT), dtype=np.float64)
    for joint in range(JOINT_COUNT):
        j_regressor[joint, rng.integers(0, VERTEX_COUNT, 40)] = 0.025

    triangles = np.arange(TRIANGLE_COUNT)
    faces = np.stack([triangles % VERTEX_COUNT,
                      (triangles + 1) % VERTEX_COUNT,
                      (triangles + 2) % VERTEX_COUNT], axis=1).astype(np.int32)

    return {
        "v_template": rng.normal(0.0, 0.30, (VERTEX_COUNT, 3)),
        "shapedirs": rng.normal(0.0, 0.02, (VERTEX_COUNT, 3, betas)),
        "J_regressor": j_regressor,
        "weights": weights,
        "kintree_table": kintree_table(),
        "f": faces,
    }


def synthetic_motion(*, frames: int = 8, seed: int = 3,
                     joint_count: int = JOINT_COUNT) -> dict[str, np.ndarray]:
    """A smooth, finite motion with the keys FlowHMR writes to ``motion.npz``."""
    rng = np.random.default_rng(seed)
    time = np.linspace(0.0, 1.0, frames, dtype=np.float64)
    phase = rng.uniform(0.0, 2.0 * np.pi, (joint_count, 3))
    amplitude = rng.uniform(0.05, 0.45, (joint_count, 3))
    poses = (amplitude[None] * np.sin(2.0 * np.pi * time[:, None, None] + phase[None])
             + 0.02 * rng.normal(size=(frames, joint_count, 3)))
    trans = np.stack([
        0.15 * time,
        0.95 + 0.05 * np.sin(2.0 * np.pi * time),
        0.10 * time,
    ], axis=1)
    return {
        "poses": poses.astype(np.float32),
        "trans": trans.astype(np.float32),
        "betas": np.zeros((1, 16), dtype=np.float32),
        "mocap_framerate": np.asarray(30, dtype=np.float32),
        "num_frames": np.asarray(frames, dtype=np.int32),
        "gender": np.asarray("neutral"),
    }


def write_npz(path, arrays: dict) -> None:
    """``np.savez`` with the same key names a real FlowHMR/body-model npz uses."""
    np.savez(path, **arrays)
