"""Independent numpy LBS reference for the GLB exporter tests.

This module deliberately does **not** import :mod:`worker.glb`: if the test ran
the exporter's own math, it would only prove self-consistency.  Here every step
(shape blend, rest joints, Rodrigues, FK, inverse-bind, weight sum) is written
from the glTF/SMPL definitions in
``.scratch/video-to-glb-v1/research/glb-export.md`` §3 and compared against the
vertices decoded back out of an exported ``.glb``.

The output is float64 in glTF space (metres, Y-up); the GLB is float32, so the
comparison tolerance is ~1e-6 m.
"""

from __future__ import annotations

import numpy as np


def _rotation_from_axis_angle(axis_angle: np.ndarray) -> np.ndarray:
    """One 3-vector axis-angle -> 3x3 rotation matrix (Rodrigues)."""
    angle = float(np.linalg.norm(axis_angle))
    if angle < 1e-12:
        return np.eye(3)
    axis = axis_angle / angle
    x, y, z = axis
    skew = np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    return np.eye(3) + np.sin(angle) * skew + (1.0 - np.cos(angle)) * (skew @ skew)


def rest_vertices_joints_offsets(model, betas):
    """``v_shaped``, absolute rest ``joints`` and parent-relative ``offsets``."""
    shape = np.asarray(model["shapedirs"], dtype=np.float64)
    template = np.asarray(model["v_template"], dtype=np.float64)
    betas = np.asarray(betas, dtype=np.float64).reshape(-1)
    count = min(betas.size, shape.shape[2])
    vertices = template.copy()
    for index in range(count):
        vertices += betas[index] * shape[:, :, index]
    joints = np.asarray(model["J_regressor"], dtype=np.float64) @ vertices
    parents = np.asarray(model["parents"], dtype=np.int64)
    offsets = joints.copy()
    for joint in range(1, len(parents)):
        offsets[joint] -= joints[parents[joint]]
    return vertices, joints, offsets


def reference_vertices(model, motion, frames):
    """Per-frame LBS vertices: ``sum_k w_k * G[joint_k] @ T(-joints[joint_k]) @ v``.

    Returns ``{frame: (V, 3) float64 array}``.
    """
    poses = np.asarray(motion["poses"], dtype=np.float64)
    joint_count = np.asarray(model["parents"]).shape[0]
    poses = poses.reshape(len(poses), joint_count, 3)
    trans = np.asarray(motion["trans"], dtype=np.float64).reshape(-1, 3)
    parents = np.asarray(model["parents"], dtype=np.int64)
    weights = np.asarray(model["weights"], dtype=np.float64)
    vertices, joints, offsets = rest_vertices_joints_offsets(model, motion["betas"])
    homogeneous = np.concatenate([vertices, np.ones((len(vertices), 1))], axis=1)

    result = {}
    for frame in frames:
        local = np.zeros((joint_count, 4, 4), dtype=np.float64)
        world = np.zeros((joint_count, 4, 4), dtype=np.float64)
        for joint in range(joint_count):
            local[joint] = np.eye(4)
            local[joint, :3, :3] = _rotation_from_axis_angle(poses[frame, joint])
            local[joint, :3, 3] = (joints[0] + trans[frame]) if joint == 0 else offsets[joint]
        world[0] = local[0]
        for joint in range(1, joint_count):
            world[joint] = world[parents[joint]] @ local[joint]
        bind = np.empty((joint_count, 4, 4), dtype=np.float64)
        for joint in range(joint_count):
            bind[joint] = np.eye(4)
            bind[joint, :3, 3] = -joints[joint]
        skinned = np.zeros((len(vertices), 3), dtype=np.float64)
        for joint in range(joint_count):
            column = weights[:, joint][:, None]
            if not np.any(column):
                continue
            matrix = world[joint] @ bind[joint]
            skinned += column * (homogeneous @ matrix.T)[:, :3]
        result[frame] = skinned
    return result
