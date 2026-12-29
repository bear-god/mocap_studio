# 修复 GLB 导出器对真实 SMPL-H 权重的兼容性

Type: task
Status: resolved
Blocked by: （无；真实权重已由工单 05 提供）

## Question

真实 `smplh/neutral/model.npz` 到位后，`worker/glb` 的导出路径暴露两个问题：

1. **拒绝导出**。真实 SMPL-H 的蒙皮权重在单个顶点上最多有 **8 个非零影响**，而导出器只保留 top-4，并在丢失权重质量超过 `DROPPED_WEIGHT_TOLERANCE = 1e-3` 时报 `skin_weights_invalid` 退出。真实模型在顶点 1998 上丢失 **6.407e-3**（0.64%），因此用真实权重**无法导出 GLB**。
2. **63 条 validator 警告**。裁剪后不足 4 个影响的顶点，`JOINTS_0` 的 padding 槽位填了非零关节号而权重为 0，Khronos validator 报 63 条 `ACCESSOR_JOINTS_USED_ZERO_WEIGHT`。

需要决定 v1 的蒙皮影响策略（top-4 + 重归一化，还是 top-8 用 `JOINTS_1`/`WEIGHTS_1`），并让真实权重下的导出达到 0 errors / 0 warnings。

## Acceptance Criteria

- 在 [`research/glb-export.md`](../research/glb-export.md) 或新 ADR 里记录选择：影响数、丢失质量上界、对 three.js / Blender / Unity / UE 的兼容性、与 [`docs/spec/v1-contracts.md`](../../../docs/spec/v1-contracts.md) 的关系。
- 真实权重导出成功（退出码 0）：
  `python -m worker.glb.npz_to_glb --npz engine/flowhmr/output/example/flowhmr_latest.npz --model engine/flowhmr/assets/body_models/smplh/neutral/model.npz --out /tmp/example_flowhmr.glb`
- Khronos validator **0 errors / 0 warnings**（当前 0 errors / 63 warnings）。
- Blender 5.3 回读 PASS（52 骨骼 / 6890 顶点 / 52 顶点组 / `motion`）；若改用 top-8，确认 Blender 导入后逐帧变形误差仍 < 1e-5 m。
- `pytest tests/` 全绿；新增一条使用真实 `model.npz` 的用例（权重缺失时 skip 或标记 slow）。
- 若影响数变化，同步更新 `docs/spec/v1-contracts.md`、`worker/glb/README.md` 与工单 06 的 Answer。

## Evidence（2026-12-06，工单 05 冒烟时发现）

```
$ .venv/bin/python -m worker.glb.npz_to_glb --npz engine/flowhmr/output/example/flowhmr_latest.npz \
    --model engine/flowhmr/assets/body_models/smplh/neutral/model.npz --out /tmp/example_flowhmr.glb
skin_weights_invalid: top-4 skin weights drop up to 6.407e-03 of the weight mass (vertex 1998); refusing to export
{"max_dropped_mass": 0.006407319485707719, "vertex": 1998}
```

运行时把 `DROPPED_WEIGHT_TOLERANCE` 临时调到 1e-2 后（**仅诊断，未改代码**）：

```
stats: frames 151 / vertices 6890 / triangles 13776 / joints 52 / glb_bytes 536568 / max_influences 8
node tests/validate_glb.cjs /tmp/example_flowhmr.glb
{"errors":0,"warnings":63,"infos":0,"hints":0}     # 全部为 ACCESSOR_JOINTS_USED_ZERO_WEIGHT
blender -b --factory-startup -P worker/glb/validate_glb_blender.py -- /tmp/example_flowhmr.glb
RESULT: PASS    # 52 bones / 6890 verts / 52 vertex groups / action 'motion' / 0..150 (5.000 s @ 30 fps)
```

## Notes

- 根因不是模型有问题：SMPL-H 的 52 关节版本在手部区域本来就可能超过 4 个影响；合成体模恰好每顶点 ≤4，所以工单 06 的测试没暴露它。
- top-4 + 重归一化是 Blender / 三方导出器的常规做法，0.64% 丢失在视觉上可忽略；top-8 更忠实，但要多写一组 attribute 并确认下游导入器都支持。
- 相关代码：`worker/glb/smplh_glb.py` 的 `skin_influences()`（`DROPPED_WEIGHT_TOLERANCE`、`MAX_INFLUENCES`）与 `JOINTS_0` 的 padding 逻辑。

## Answer

选择 **top-4 + 重归一化**（不启用 top-8），记录在
[`docs/adr/0003-glb-skinning-top4.md`](../../../docs/adr/0003-glb-skinning-top4.md)。

- 真实 SMPL-H 权重单顶点最多 8 个非零影响（6890 顶点中 845 个 >4），top-4 裁剪最大丢弃
  `6.407e-3`（顶点 1998，0.64%），24 个顶点丢弃 >1e-3；相对完整权重的最大顶点差实测
  `4.24e-4 m`（平均约 4e-6 m），视觉不可辨。
- 实现：`DROPPED_WEIGHT_TOLERANCE` 由 `1e-3` 调到 `1e-2`；`skin_influences()` 保持 top-4
  重归一化，并把 `WEIGHTS_0 == 0` 的 padding 槽位 `JOINTS_0` 置 0。
- 同步文档：`docs/adr/0003-glb-skinning-top4.md`、`docs/spec/v1-contracts.md`（错误表与 §9.4）、
  `worker/glb/README.md`；新增真实模型回归测试与 8 影响/6.4e-3 裁剪、padding 槽位测试。

验证（2026-12-29，真实权重 `engine/flowhmr/assets/body_models/smplh/neutral/model.npz`）：

```bash
.venv/bin/python -m worker.glb.npz_to_glb \
  --npz engine/flowhmr/output/example/flowhmr_latest.npz \
  --model engine/flowhmr/assets/body_models/smplh/neutral/model.npz \
  --out /tmp/example_flowhmr.glb
# exit 0：151 帧 / 6890 顶点 / 52 关节 / 536,568 B / max_influences=8 / dropped_weight_mass=6.407e-3

node tests/validate_glb.cjs /tmp/example_flowhmr.glb
# {"errors":0,"warnings":0,"infos":0,"hints":0}

blender -b --factory-startup --python-exit-code 1 \
  -P worker/glb/validate_glb_blender.py -- \
  /tmp/example_flowhmr.glb --reference /tmp/example_flowhmr_ref.npz
# RESULT: PASS（52 骨骼 / 6890 顶点 / 52 顶点组 / action motion / 0..150，5.000 s @30fps）
# 用裁剪后权重生成 reference：3 帧最大误差 7.38e-7 m（阈值 1e-5 m）

.venv/bin/python -m pytest tests/ -q
# 39 passed
```
