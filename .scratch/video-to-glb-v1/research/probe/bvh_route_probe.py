"""Probe route (f): npz -> BVH -> Blender headless (import BVH, build the SMPL-H
skinned mesh from the body model arrays) -> export GLB.

Run:  blender -b --factory-startup -P bvh_route_probe.py
Reads  /tmp/glbexp/probe.bvh and /tmp/glbexp/bvh_probe_data.npz
Writes /tmp/glbexp/bvh_route.glb and cross-checks the deformed vertices against
the numpy LBS reference at 4 frames.
"""
import os
import sys
import time

import bpy
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smplh_glb as M  # noqa: E402  (numpy-only helper module)

OUT = "/tmp/glbexp"
DATA = np.load(f"{OUT}/bvh_probe_data.npz")
REF = {int(k[1:]): DATA[k] for k in DATA.files if k.startswith("f") and k[1:].isdigit()}
V_SHAPED = DATA["v_shaped"].astype(np.float64)
FACES = DATA["faces"]
IDX, WTS = DATA["idx"], DATA["wts"]
JOINTS = DATA["joints"]
NAMES = list(M.JOINT_NAMES)

t0 = time.perf_counter()
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.fps = 30
print("import props:", [p for p in bpy.ops.import_anim.bvh.get_rna_type().properties.keys()])
bpy.ops.import_anim.bvh(filepath=f"{OUT}/probe.bvh", global_scale=1.0)
arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
assert arms, "no armature from BVH"
arm = arms[0]
print("armature:", arm.name, "bones:", len(arm.data.bones), "action:",
      arm.animation_data.action.name if arm.animation_data else None)
root = arm.data.bones[0]
print("root bone head (Blender):", list(root.head_local), " expected SMPL pelvis:", JOINTS[0].tolist())
converted = np.allclose(np.array(root.head_local), JOINTS[0]) is False
print("BVH importer converted Y-up -> Z-up:", converted)
t_import = time.perf_counter()

# ---- build the skinned mesh in the same space the armature lives in --------
if converted:
    mesh_co = np.stack([V_SHAPED[:, 0], -V_SHAPED[:, 2], V_SHAPED[:, 1]], axis=1)
else:
    mesh_co = V_SHAPED
mesh = bpy.data.meshes.new("SMPL_H_body")
mesh.from_pydata(mesh_co.tolist(), [], FACES.tolist())
mesh.update()
for poly in mesh.polygons:
    poly.use_smooth = True
mesh_obj = bpy.data.objects.new("SMPL_H_body", mesh)
scene.collection.objects.link(mesh_obj)
for j in range(52):
    # NB: arm.data.bones is in BVH traversal order, NOT model joint order; use the
    # authoritative joint-name list so vertex j lands in bone j.
    group = mesh_obj.vertex_groups.new(name=NAMES[j])
    for slot in range(4):
        sel = np.nonzero(IDX[:, slot] == j)[0]
        for v in sel:
            group.add([int(v)], float(WTS[v, slot]), "REPLACE")
mesh_obj.parent = arm
mod = mesh_obj.modifiers.new("Armature", "ARMATURE")
mod.object = arm
if not converted:
    # The BVH importer left Y-up data inside Blender's Z-up world. Rotate the
    # armature object so the glTF exporter's Z-up -> Y-up conversion cancels out.
    from math import radians
    arm.rotation_euler = (radians(90), 0.0, 0.0)
t_bind = time.perf_counter()

action = arm.animation_data.action
scene.frame_start, scene.frame_end = [int(x) for x in action.frame_range]
bpy.ops.export_scene.gltf(filepath=f"{OUT}/bvh_route.glb", export_format="GLB",
                          export_animations=True, export_yup=True,
                          export_anim_slide_to_zero=True)
t_export = time.perf_counter()
size = os.path.getsize(f"{OUT}/bvh_route.glb")
print(f"TIMING import_bvh={t_import - t0:.2f}s bind_mesh={t_bind - t_import:.2f}s "
      f"export={t_export - t_bind:.2f}s total={t_export - t0:.2f}s size={size}")

# ---- verify: re-import the exported GLB and compare deformed vertices ------
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.render.fps = 30
bpy.ops.import_scene.gltf(filepath=f"{OUT}/bvh_route.glb")
meshes = [o for o in bpy.data.objects if o.type == "MESH"]
arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
print("re-imported:", [(o.name, len(o.data.vertices)) for o in meshes],
      "bones:", [len(a.data.bones) for a in arms])
mesh_obj = max(meshes, key=lambda o: len(o.data.vertices))


def to_gltf_yup(co):
    return np.stack([co[:, 0], co[:, 2], -co[:, 1]], axis=1)


def evaluate(frame):
    bpy.context.scene.frame_set(frame)
    dg = bpy.context.evaluated_depsgraph_get()
    ev = mesh_obj.evaluated_get(dg)
    me = ev.to_mesh()
    co = np.empty((len(me.vertices), 3))
    me.vertices.foreach_get("co", co.reshape(-1))
    ev.to_mesh_clear()
    m = np.array(ev.matrix_world)
    return co @ m[:3, :3].T + m[:3, 3]


worst, offsets = 0.0, set()
for f, expected in sorted(REF.items()):
    best = (None, 1e9)
    for bf in range(f - 2, f + 3):
        got = to_gltf_yup(evaluate(bf))
        n = min(len(got), len(expected))
        err = float(np.abs(got[:n] - expected[:n]).max())
        if err < best[1]:
            best = (bf, err)
    offsets.add(best[0] - f)
    worst = max(worst, best[1])
    print(f"ref frame {f:2d}: blender frame {best[0]:2d}, max vertex error {best[1]:.3e} m")
print(f"WORST {worst:.3e} m, frame offsets {sorted(offsets)}")
import json, struct
raw = open(f"{OUT}/bvh_route.glb", "rb").read()
jlen = struct.unpack("<I", raw[12:16])[0]
doc = json.loads(raw[20:20 + jlen])
anim = doc["animations"][0]
t = doc["accessors"][anim["samplers"][0]["input"]]
print("glTF time accessor: count", t["count"], "min", t["min"], "max", t["max"])
