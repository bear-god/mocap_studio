"""在 Blender 无头模式下渲染 GLB 指定帧，用于验收的目视检查。

用法：

    blender -b --factory-startup --python-exit-code 1 \\
        -P scripts/acceptance_render.py -- <glb> <out.png> <frame>
"""

from __future__ import annotations

import os
import sys

import bpy
from mathutils import Vector


def _script_args() -> list[str]:
    return sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def _frame_bounds(mesh_obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = mesh_obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    coords = [evaluated.matrix_world @ vertex.co for vertex in mesh.vertices]
    evaluated.to_mesh_clear()
    minimum = Vector((min(c.x for c in coords), min(c.y for c in coords), min(c.z for c in coords)))
    maximum = Vector((max(c.x for c in coords), max(c.y for c in coords), max(c.z for c in coords)))
    return minimum, maximum


def main() -> int:
    args = _script_args()
    if len(args) != 3:
        print("usage: acceptance_render.py -- <glb> <out.png> <frame>", file=sys.stderr)
        return 2
    glb_path, out_path, frame_text = args
    frame = int(frame_text)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 30
    scene.render.resolution_x = 720
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = out_path
    scene.render.film_transparent = False
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 24
    scene.cycles.use_denoising = False

    scene.world = bpy.data.worlds.new("MocapWorld")
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (0.03, 0.04, 0.06, 1.0)
    background.inputs["Strength"].default_value = 0.6

    bpy.ops.import_scene.gltf(filepath=glb_path)
    scene.frame_set(frame)
    bpy.context.view_layer.update()

    skinned = [
        obj for obj in bpy.data.objects
        if obj.type == "MESH"
        and any(modifier.type == "ARMATURE" for modifier in obj.modifiers)
    ]
    if not skinned:
        print("FAIL: no skinned mesh found", file=sys.stderr)
        return 1
    mesh_obj = skinned[0]
    minimum, maximum = _frame_bounds(mesh_obj)
    center = (minimum + maximum) * 0.5
    span = max(maximum.x - minimum.x, maximum.y - minimum.y, maximum.z - minimum.z, 0.5)

    ground = bpy.data.meshes.new("Ground")
    ground.from_pydata(
        [(-4, -4, 0), (4, -4, 0), (4, 4, 0), (-4, 4, 0)],
        [],
        [(0, 1, 2, 3)],
    )
    ground.update()
    ground_obj = bpy.data.objects.new("Ground", ground)
    scene.collection.objects.link(ground_obj)
    ground_material = bpy.data.materials.new("GroundMaterial")
    ground_material.use_nodes = True
    ground_bsdf = ground_material.node_tree.nodes["Principled BSDF"]
    ground_bsdf.inputs["Base Color"].default_value = (0.025, 0.03, 0.045, 1.0)
    ground_bsdf.inputs["Roughness"].default_value = 1.0
    ground_obj.data.materials.append(ground_material)

    camera_data = bpy.data.cameras.new("AcceptanceCamera")
    camera_data.lens = 50
    camera = bpy.data.objects.new("AcceptanceCamera", camera_data)
    scene.collection.objects.link(camera)
    camera.location = Vector((center.x + span * 1.15, center.y - span * 2.9, center.z + span * 0.25))
    direction = center - camera.location
    camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    scene.camera = camera

    key_data = bpy.data.lights.new("KeyLight", type="AREA")
    key_data.energy = 500
    key_data.size = 3.0
    key = bpy.data.objects.new("KeyLight", key_data)
    key.location = Vector((center.x + 2.5, center.y - 3.0, center.z + 3.5))
    key.rotation_euler = (center - key.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(key)

    fill_data = bpy.data.lights.new("FillLight", type="AREA")
    fill_data.energy = 180
    fill_data.size = 3.0
    fill = bpy.data.objects.new("FillLight", fill_data)
    fill.location = Vector((center.x - 3.0, center.y - 1.5, center.z + 2.0))
    fill.rotation_euler = (center - fill.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(fill)

    bpy.ops.render.render(write_still=True)
    if not os.path.isfile(out_path):
        print(f"FAIL: render output missing: {out_path}", file=sys.stderr)
        return 1
    print(
        f"RENDER OK frame={frame} out={out_path} "
        f"bounds=({minimum.x:.3f},{minimum.y:.3f},{minimum.z:.3f}).."
        f"({maximum.x:.3f},{maximum.y:.3f},{maximum.z:.3f})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
