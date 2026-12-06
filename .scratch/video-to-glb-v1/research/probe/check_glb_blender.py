"""Blender headless cross-check of a GLB written by smplh_glb.py.

Imports the GLB with Blender's own glTF importer and compares deformed vertex
positions at selected frames against the numpy LBS reference (reference.npz).
Run:  blender -b --factory-startup -P check_glb_blender.py
"""
import bpy
import numpy as np

GLB = "/tmp/glbexp/demo.glb"
REF = "/tmp/glbexp/reference.npz"

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.render.fps = 30
bpy.ops.import_scene.gltf(filepath=GLB)

meshes = [o for o in bpy.data.objects if o.type == "MESH" and o.name.startswith("SMPL_H")]
arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
print("== imported ==")
print("  meshes:", [(o.name, len(o.data.vertices)) for o in meshes])
print("  armatures:", [(o.name, len(o.data.bones)) for o in arms])
print("  actions:", [a.name for a in bpy.data.actions])
assert len(meshes) == 1 and len(arms) == 1
mesh_obj, arm = meshes[0], arms[0]
print("  vertex groups:", len(mesh_obj.vertex_groups), "armature modifier:",
      any(m.type == "ARMATURE" for m in mesh_obj.modifiers))


def evaluated_world_vertices():
    dg = bpy.context.evaluated_depsgraph_get()
    ev = mesh_obj.evaluated_get(dg)
    me = ev.to_mesh()
    co = np.empty((len(me.vertices), 3), dtype=np.float64)
    me.vertices.foreach_get("co", co.reshape(-1))
    ev.to_mesh_clear()
    m = np.array(ev.matrix_world)
    return co @ m[:3, :3].T + m[:3, 3]


def blender_to_gltf(co):
    """Blender Z-up -> glTF Y-up: (x, y, z)_blender = (x, -z_gltf, y_gltf)."""
    return np.stack([co[:, 0], co[:, 2], -co[:, 1]], axis=1)


ref = np.load(REF)
frames = [int(k[1:]) for k in ref.files if k.startswith("f") and k[1:].isdigit()]
worst = 0.0
for f in sorted(frames):
    bpy.context.scene.frame_set(f)     # glTF t = f/30 s -> Blender frame f at 30 fps
    got = blender_to_gltf(evaluated_world_vertices())
    err = float(np.abs(got - ref[f"f{f}"]).max())
    worst = max(worst, err)
    print(f"frame {f:3d}: max vertex error {err:.3e} m")
print(f"WORST over {len(frames)} frames: {worst:.3e} m  (float32 is ~1e-6 m at 1 m scale)")
