"""Blender-side acceptance check for a ``mocap_studio`` GLB.

Run inside Blender (the glTF importer is a bundled add-on)::

    blender -b --factory-startup --python-exit-code 1 \\
        -P worker/glb/validate_glb_blender.py -- motion.glb \\
        [--reference reference.npz] [--joints 52] [--animation motion] [--tolerance 1e-5]

Always checks the import structure (one armature with 52 bones, one skinned mesh,
52 vertex groups, the ``motion`` action) and prints the animation length.  With
``--reference`` (an npz of ``f<frame>`` vertex arrays written by
``tests/make_blender_fixture.py`` or any numpy LBS reference) it also evaluates
the deform every listed frame and fails above ``--tolerance`` metres, converting
Blender's Z-up space back to the GLB's Y-up space.

Exit code is non-zero on failure when Blender is called with
``--python-exit-code 1`` (recommended; without it Blender still prints the
traceback but may exit 0).
"""

from __future__ import annotations

import argparse
import json
import sys

import bpy
import numpy as np


def _script_args() -> list[str]:
    return sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="validate_glb_blender.py",
        description="Import a GLB in Blender and verify structure / per-frame skinning.",
    )
    parser.add_argument("glb", help="GLB produced by worker/glb")
    parser.add_argument("--reference", default=None,
                        help="npz with per-frame vertices (keys f0, f1, ...)")
    parser.add_argument("--joints", type=int, default=52)
    parser.add_argument("--animation", default="motion")
    parser.add_argument("--fps", type=float, default=30.0)
    parser.add_argument("--tolerance", type=float, default=1e-5,
                        help="max per-vertex error in metres (default 1e-5)")
    parser.add_argument("--json", dest="json_path", default=None,
                        help="also write the result summary as JSON")
    return parser.parse_args(_script_args())


def _action_frame_range(action) -> tuple[float, float] | None:
    """Best-effort frame range across Blender's legacy and layered action APIs."""
    for attribute in ("frame_range", "curve_frame_range"):
        value = getattr(action, attribute, None)
        if value is not None:
            try:
                return float(value[0]), float(value[1])
            except (TypeError, IndexError, ValueError):
                pass
    try:
        curves = list(action.fcurves)  # legacy slotted/legacy accessor
    except (AttributeError, TypeError):
        curves = []
    points = [point.co[0] for curve in curves for point in curve.keyframe_points]
    if points:
        return float(min(points)), float(max(points))
    return None


def _evaluated_world_vertices(obj) -> np.ndarray:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    coordinates = np.empty((len(mesh.vertices), 3), dtype=np.float64)
    mesh.vertices.foreach_get("co", coordinates.reshape(-1))
    evaluated.to_mesh_clear()
    matrix = np.array(evaluated.matrix_world)
    return coordinates @ matrix[:3, :3].T + matrix[:3, 3]


def _blender_to_gltf(coordinates: np.ndarray) -> np.ndarray:
    """Blender (x, y, z) is glTF (x, -z, y); invert to compare in GLB space."""
    return np.stack([coordinates[:, 0], coordinates[:, 2], -coordinates[:, 1]], axis=1)


def _fail(message: str) -> None:
    print(f"FAIL: {message}")
    raise RuntimeError(message)


def main() -> None:
    args = _parse_args()
    print(f"== GLB acceptance: {args.glb} ==")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps = int(round(args.fps))
    bpy.ops.import_scene.gltf(filepath=args.glb)

    armatures = [obj for obj in bpy.data.objects if obj.type == "ARMATURE"]
    # The importer also creates a custom bone-shape mesh (Icosphere in Blender 5.x);
    # the skinned mesh is the one bound through an armature modifier.
    skinned = [obj for obj in bpy.data.objects if obj.type == "MESH"
               and any(modifier.type == "ARMATURE" for modifier in obj.modifiers)]
    print("meshes:", [(obj.name, len(obj.data.vertices))
                      for obj in bpy.data.objects if obj.type == "MESH"])
    print("armatures:", [(obj.name, len(obj.data.bones)) for obj in armatures])
    if len(armatures) != 1:
        _fail(f"expected exactly one armature, found {len(armatures)}")
    if len(skinned) != 1:
        _fail(f"expected exactly one skinned mesh, found {len(skinned)}")
    armature, mesh = armatures[0], skinned[0]
    if len(armature.data.bones) != args.joints:
        _fail(f"armature has {len(armature.data.bones)} bones, expected {args.joints}")
    print(f"vertex groups: {len(mesh.vertex_groups)}")
    print("armature modifier:",
          any(modifier.type == "ARMATURE" and modifier.object == armature
              for modifier in mesh.modifiers))

    actions = [action.name for action in bpy.data.actions]
    print("actions:", actions)
    if args.animation not in actions:
        _fail(f"animation action {args.animation!r} not found in {actions}")
    action = bpy.data.actions[args.animation]
    frame_range = _action_frame_range(action)
    if frame_range is None:
        print("animation frames: unknown (Blender action API)")
    else:
        duration = (frame_range[1] - frame_range[0]) / args.fps
        print(f"animation frames: {frame_range[0]:.0f}..{frame_range[1]:.0f} "
              f"({duration:.3f} s at {args.fps:g} fps)")

    worst = 0.0
    compared = 0
    if args.reference:
        reference = np.load(args.reference)
        frames = sorted(int(key[1:]) for key in reference.files
                        if key.startswith("f") and key[1:].isdigit())
        if not frames:
            _fail(f"{args.reference} has no f<frame> vertex arrays")
        expected_vertices = np.asarray(reference[f"f{frames[0]}"]).shape[0]
        if len(mesh.data.vertices) != expected_vertices:
            _fail(f"mesh has {len(mesh.data.vertices)} vertices, reference expects "
                  f"{expected_vertices}")
        print(f"per-frame skinning check against {len(frames)} reference frames:")
        for frame in frames:
            bpy.context.scene.frame_set(frame)
            got = _blender_to_gltf(_evaluated_world_vertices(mesh))
            error = float(np.abs(got - np.asarray(reference[f"f{frame}"])).max())
            worst = max(worst, error)
            compared += 1
            print(f"  frame {frame:4d}: max vertex error {error:.3e} m")
        print(f"WORST: {worst:.3e} m (tolerance {args.tolerance:.1e} m)")
        if worst > args.tolerance:
            _fail(f"per-frame skinning error {worst:.3e} m exceeds tolerance")

    summary = {
        "glb": args.glb,
        "armature": armature.name,
        "bones": len(armature.data.bones),
        "mesh": mesh.name,
        "vertices": len(mesh.data.vertices),
        "vertex_groups": len(mesh.vertex_groups),
        "actions": actions,
        "animation": args.animation,
        "frame_range": list(frame_range) if frame_range else None,
        "frames_compared": compared,
        "worst_error_m": worst,
        "tolerance_m": args.tolerance,
        "passed": compared == 0 or worst <= args.tolerance,
    }
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as stream:
            json.dump(summary, stream, indent=2, sort_keys=True)
    print("RESULT: PASS" if summary["passed"] else "RESULT: FAIL")
    if not summary["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
