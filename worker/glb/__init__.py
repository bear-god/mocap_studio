"""Pure-Python SMPL-H motion ``.npz`` -> skinned, animated GLB exporter.

Public API (stable for the worker in ticket 08)::

    from worker.glb import GlbExportError, build_glb, export_npz_to_glb, load_body_model

    stats = export_npz_to_glb("motion.npz", "model.npz", "motion.glb")

The exporter depends only on numpy + the Python standard library: no torch, no
Blender, no Node, no glTF library.  See ``worker/glb/README.md`` for the format
contract and verification commands.
"""

from .smplh_glb import (
    DEFAULT_ANIMATION_NAME,
    DEFAULT_NODE_PREFIX,
    JOINT_COUNT,
    JOINT_NAMES,
    MAX_INFLUENCES,
    BodyModelInvalidError,
    BodyModelMissingError,
    GlbExportError,
    MotionInvalidError,
    SkinWeightsError,
    UnsupportedJointCountError,
    build_glb,
    export_npz_to_glb,
    load_body_model,
    validated_body_model,
    validated_motion,
)

__all__ = [
    "DEFAULT_ANIMATION_NAME",
    "DEFAULT_NODE_PREFIX",
    "JOINT_COUNT",
    "JOINT_NAMES",
    "MAX_INFLUENCES",
    "BodyModelInvalidError",
    "BodyModelMissingError",
    "GlbExportError",
    "MotionInvalidError",
    "SkinWeightsError",
    "UnsupportedJointCountError",
    "build_glb",
    "export_npz_to_glb",
    "load_body_model",
    "validated_body_model",
    "validated_motion",
]
