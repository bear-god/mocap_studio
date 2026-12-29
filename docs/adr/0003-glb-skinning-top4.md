# 0003 GLB 蒙皮保留 top-4 并重归一化

真实 SMPL-H `smplh/neutral/model.npz` 的蒙皮权重在单个顶点上最多有 **8 个非零影响**
（6890 个顶点中 845 个超过 4 个影响，6 个达到 8 个）。v1 导出器只写一组
`JOINTS_0`/`WEIGHTS_0`（每顶点 4 个影响）。若按 top-4 裁剪，最多在顶点 1998 丢弃
**6.407e-3（0.64%）** 的权重质量（24 个顶点丢弃超过 1e-3），且裁剪后零权重 padding 槽位
保留了非零关节号，Khronos validator 报 63 条 `ACCESSOR_JOINTS_USED_ZERO_WEIGHT`。
我们决定：**保持单组 top-4，裁剪后重归一化，丢弃质量硬上限 1e-2（1%），零权重槽位的
关节号写 0**；真实模型导出时 `dropped_weight_mass = 6.407e-3`，验收要求 0 errors / 0 warnings。

## Considered Options

- **top-8（再增加 `JOINTS_1`/`WEIGHTS_1`）**：最忠实于原始 8 影响，但要新增一组顶点属性，
  GLB 与 JSON 更大；需要下游导入器支持多组 joint/weight attribute，而不同引擎/版本对第二组
  影响的支持并不一致（部分导入器会静默截断到 4 个）。实测 top-4 相对完整权重在真实
  151 帧片段上最大顶点差仅 **4.24e-4 m**（0.42 mm），平均约 4e-6 m，视觉上不可辨。
- **保持 1e-3 容差拒绝导出**：会拒绝真实 SMPL-H 权重，直接阻塞 worker（工单 08）与验收（工单 11）。
- **只放宽容差、不修 padding**：导出能过但有 63 条 validator warnings，不满足验收。

## Consequences

- `worker/glb/smplh_glb.py`：`DROPPED_WEIGHT_TOLERANCE = 1e-2`；`skin_influences()` 在裁剪后
  重归一化，并把 `WEIGHTS_0` 为 0 的槽位 `JOINTS_0` 置 0。
- GLB 契约仍为 4 影响一组（`JOINTS_0` ubyte×4 / `WEIGHTS_0` float32×4，权重行和 1）；不新增属性。
  该形态是 three.js `GLTFLoader`、Blender 导入器、Unity glTFast、UE glTF 导入器共同支持的最小公共子集。
- 相关规格同步：`docs/spec/v1-contracts.md` 的错误表与 §9.4 改为 `> 1e-2`；
  `worker/glb/README.md` 记录 top-4 取舍与真实模型实测。
- 验收证据（2026-12-29，真实权重 + `engine/flowhmr/output/example/flowhmr_latest.npz`）：
  Khronos validator `0 errors / 0 warnings / 0 infos / 0 hints`；Blender 5.3 无头回读
  PASS（52 骨骼 / 6890 顶点 / 52 顶点组 / `motion`），用裁剪后权重生成参考时逐帧最大误差
  7.38e-7 m；真实模型回归测试纳入 `pytest tests/`（权重缺失时自动 skip）。
