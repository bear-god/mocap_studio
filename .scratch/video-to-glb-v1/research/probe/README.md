# Probe：视频→GLB v1 的实测脚本（调研产物）

这些脚本是 `.scratch/video-to-glb-v1/research/glb-export.md` 里所有"实测"数字的来源。
**SMPL-H 的 `model.npz` 当前不在本 checkout**（需 MANO 许可），所以所有端到端验证都用
`smplh_glb.synthetic_body_model()` 生成的**同形状合成体模**（6890 顶点 / 13776 面 / 52 关节 /
`weights` 每顶点 ≤4 影响）。导出算法与体积/耗时与真实模型一致；只是"人形"是假的。

依赖：系统 `python3` + `numpy`（验证用的 Blender 是 5.3.0 `/usr/sbin/blender`，可选）。
不要用系统 python 跑 FlowHMR 推理（那是另一个 Python 3.11 venv）。

| 脚本 | 作用 |
|---|---|
| `smplh_glb.py` | **推荐方案（a）的参考实现**：SMPL-H body model + motion npz → GLB（纯 numpy，366 行） |
| `probe_full.py` | 用仓库 demo npz（155 帧）+ 30 s 合成片段（900 帧）跑导出、写 LBS 参考、打印体积/耗时 |
| `check_glb_blender.py` | Blender 无头导入 GLB，逐帧蒙皮顶点 vs numpy LBS（验收主力） |
| `bench_blender.py` | 方案（b）：Blender bpy 直接建骨架/蒙皮/动画并导出 GLB（`--frames N --smooth`） |
| `probe_bvh_route_data.py` | 方案（f）第一步：npz→BVH + 生成 LBS 参考（`python probe_bvh_route_data.py 900`） |
| `bvh_route_probe.py` | 方案（f）第二/三步：Blender 导入 BVH、建蒙皮网格、导出 GLB、回读对比 |
| `validate.cjs` | Khronos glTF-Validator 包装（`node validate.cjs x.glb`） |

复现（从仓库根目录）：

```bash
# 推荐方案：导出 + 校验 + 几何验证
python .scratch/video-to-glb-v1/research/probe/probe_full.py
(cd .scratch/video-to-glb-v1/research/probe && npm install --no-save gltf-validator)
node  .scratch/video-to-glb-v1/research/probe/validate.cjs /tmp/glbexp/long.glb   # 期望 0/0/0/0
blender -b --factory-startup -P .scratch/video-to-glb-v1/research/probe/check_glb_blender.py

# Blender 直接建骨架（方案 b）基准
blender -b --factory-startup -P .scratch/video-to-glb-v1/research/probe/bench_blender.py -- --frames 900 --smooth

# BVH 路线（方案 f）
python .scratch/video-to-glb-v1/research/probe/probe_bvh_route_data.py 900
blender -b --factory-startup -P .scratch/video-to-glb-v1/research/probe/bvh_route_probe.py
```

产物写到 `/tmp/glbexp/`（`demo.glb` / `long.glb` / `bvh_route.glb` / `reference.npz`），可随时重建。

实测结论（详见 `../glb-export.md`）：

- 纯 Python 方案：155 帧 **539,888 B / 0.037 s**；900 帧 **1,171,716 B / 0.174 s**；
  Khronos validator **0 errors / 0 warnings / 0 infos / 0 hints**；
  Blender 5.3 无头逐帧对比最大误差 **9.785e-07 m**。
- Blender bpy 方案：900 帧 8.5 s；smooth 1.15 MB / flat 1.76 MB；validator 0 error + 1 warning
  （`NODE_SKINNED_MESH_NON_ROOT`）。
- BVH→Blender→GLB 方案：900 帧 1.54 s / 1,159,428 B / 误差 6.7e-05 m（BVH 文本 6 位小数）/
  validator 0 error + 1 warning；BVH 文本中间产物 1.44 MB。
