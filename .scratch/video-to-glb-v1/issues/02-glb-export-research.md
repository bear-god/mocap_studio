# 研究：GLB 导出实现路线

Type: research
Status: resolved
Blocked by: （无）

## Question

如何把 FlowHMR 产出的 SMPL-H 运动 `.npz` 转成带蒙皮与关节动画的 GLB？在纯 Python、Blender 无头、BVH 中间格式、浏览器生成等路线里，哪条适合 v1？需要哪些数据、如何验证正确性、体积与耗时如何？

## Answer

结论详见 [`research/glb-export.md`](../research/glb-export.md)（721 行，含方案对比、数据流伪代码、验收方法与来源）。

- **v1 采用纯 Python（numpy + 标准库）手写 glTF 2.0 / GLB**，在 Python worker 里写完 `motion.npz` 后直接生成 `motion.glb`：52 关节 skin + 逐帧关节四元数 + 根位移；米、Y-up、不再做额外旋转（npz 已烘焙 180° Y）。
- **正确性已双重验证**：Khronos glTF-Validator 0 errors / 0 warnings；Blender 5.3 无头回读逐帧蒙皮顶点误差 9.8e-7 m（float32 极限）。
- **实测体积/耗时**：900 帧（30 秒）= 1.12 MB / 0.17 s；155 帧 = 540 KB / 0.04 s。
- **备选**：Blender 无头路线可行但慢 10–50 倍、多 276 MB 运行时依赖，仅作验收工具；BVH→Blender 路线误差 6.7e-5 m，如需 `.bvh` 附加产物再考虑。
- **可复用原型**：`research/probe/smplh_glb.py`（366 行，可直接改造为生产代码）、`check_glb_blender.py`、`validate.cjs`。
- **硬前提**：SMPL-H body model（`assets/body_models/smplh/neutral/model.npz`）必须在位；当前 checkout 缺失，本轮端到端验证使用同形状合成体模完成。
