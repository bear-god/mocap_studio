"""Benchmark: build the same 52-bone / 6890-vertex / 900-frame character inside
Blender and export GLB, to compare route (b) Blender-bpy against the pure-numpy
writer.  Geometry is the synthetic stand-in shared with smplh_glb.py.

Run:  blender -b --factory-startup -P bench_blender.py
"""
import sys
import time

import bpy
import numpy as np

sys.path.insert(0, "/home/beargod/projects/mocap_studio/.scratch/video-to-glb-v1/research/probe")
import smplh_glb as M  # noqa: E402

OUT = "/tmp/glbexp/blender_route.glb"
FRAMES = int(sys.argv[sys.argv.index("--frames") + 1]) if "--frames" in sys.argv else 900
t_start = time.perf_counter()

model = M.synthetic_body_model()
motion = {
    "poses": np.random.default_rng(3).normal(0, 0.2, (FRAMES, 52, 3)).astype(np.float32),
    "trans": np.zeros((FRAMES, 3), dtype=np.float32),
    "betas": np.zeros((1, 16), dtype=np.float32),
    "mocap_framerate": np.asarray(30),
}
v_shaped, joints, offsets = M.rest_geometry(model, motion["betas"])
parents = model["parents"]
faces = model["faces"]

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.fps = 30

# ---- armature -----------------------------------------------------------------
arm_data = bpy.data.armatures.new("SMPL_H")
arm_obj = bpy.data.objects.new("SMPL_H", arm_data)
scene.collection.objects.link(arm_obj)
bpy.context.view_layer.objects.active = arm_obj
bpy.ops.object.mode_set(mode="EDIT")
edit_bones = []
for j in range(52):
    eb = arm_data.edit_bones.new(M.JOINT_NAMES[j])
    head = joints[j]
    kids = [c for c in range(52) if parents[c] == j]
    tail = joints[kids[0]] if kids else head + np.array([0.0, 0.05, 0.0])
    if np.linalg.norm(tail - head) < 1e-4:
        tail = head + np.array([0.0, 0.05, 0.0])
    eb.head = head
    eb.tail = tail
    edit_bones.append(eb)
for j in range(52):
    if parents[j] >= 0:
        edit_bones[j].parent = edit_bones[parents[j]]
        edit_bones[j].use_connect = False
bpy.ops.object.mode_set(mode="OBJECT")

# ---- mesh + skin --------------------------------------------------------------
mesh = bpy.data.meshes.new("SMPL_H_body")
mesh.from_pydata(v_shaped.tolist(), [], faces.tolist())
mesh.update()
if "--smooth" in sys.argv:
    for poly in mesh.polygons:
        poly.use_smooth = True
mesh_obj = bpy.data.objects.new("SMPL_H_body", mesh)
scene.collection.objects.link(mesh_obj)
idx, wts = M.skin_influences(model["weights"])
groups = [mesh_obj.vertex_groups.new(name=M.JOINT_NAMES[j]) for j in range(52)]
for j in range(52):
    pass
# bulk add: one call per (joint, weight-bucket) to keep it bearable
for slot in range(4):
    for j in range(52):
        sel = np.nonzero((idx[:, slot] == j) & (wts[:, slot] > 0))[0]
        if not len(sel):
            continue
        w = float(wts[sel[0], slot])
        groups[j].add(sel.tolist(), w, "REPLACE")
mesh_obj.parent = arm_obj
mod = mesh_obj.modifiers.new("Armature", "ARMATURE")
mod.object = arm_obj

# ---- action: 52 bones x FRAMES quaternion keys --------------------------------
arm_obj.animation_data_create()
action = bpy.data.actions.new("motion")
arm_obj.animation_data.action = action
rng = np.random.default_rng(5)
quats = rng.normal(size=(FRAMES, 52, 4))
quats /= np.linalg.norm(quats, axis=-1, keepdims=True)
for j in range(52):
    for f in range(FRAMES):
        pb = arm_obj.pose.bones[M.JOINT_NAMES[j]]
        pb.rotation_mode = "QUATERNION"
        pb.rotation_quaternion = quats[f, j]
        pb.keyframe_insert("rotation_quaternion", frame=f)
t_anim = time.perf_counter()

bpy.ops.export_scene.gltf(filepath=OUT, export_format="GLB", export_animations=True)
t_end = time.perf_counter()
import os
print(f"RESULT frames={FRAMES} verts={len(v_shaped)} glb_bytes={os.path.getsize(OUT)} "
      f"total={t_end - t_start:.1f}s anim={t_anim - t_start:.1f}s export={t_end - t_anim:.1f}s")
