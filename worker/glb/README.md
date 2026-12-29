# worker/glb — SMPL-H npz 转蒙皮动画 GLB

纯 Python（仅 `numpy` + 标准库）导出器：读 FlowHMR 写出的 `motion.npz` 和
SMPL-H `model.npz`，手写 glTF 2.0 / GLB 容器。不依赖 torch、Blender、Node、glTF 库，
推理 worker 允许在同一进程里直接调用。

契约：[`docs/spec/v1-contracts.md` §9](../../docs/spec/v1-contracts.md#9-glb-契约)；
决策记录：[`docs/adr/0002-pure-python-glb-export.md`](../../docs/adr/0002-pure-python-glb-export.md)。

## 产物契约

| 项 | 值 |
|---|---|
| 文件 | GLB（glTF 2.0，单 buffer，无外部资源） |
| 网格 | 6890 顶点 / 13776 三角面，rest pose = SMPL-H T-pose + `betas` 体型 |
| 属性 | `POSITION`、`NORMAL`（面积加权平滑法线）、`JOINTS_0`（ubyte×4）、`WEIGHTS_0`（float×4）；top-4 重归一化，零权重 padding 槽位关节号为 0 |
| 骨架 | 1 个 skin，52 关节，节点名 `Pelvis` / `L_Hip` / … / `R_Thumb3`（`fbx_utils.SMPLH_JOINT2NUM`） |
| 动画 | 1 条，默认名 `motion`；52 条 rotation + 1 条 Pelvis translation，`LINEAR`，t ∈ [0, (T−1)/30] |
| 空间 | 米、Y-up、角色正面 ≈ +Z；**不做任何额外旋转**（FlowHMR 已把 180° Y 烘焙进 npz） |
| 材质 | 单个 `pbrMetallicRoughness` 纯色（0.78, 0.72, 0.66），`doubleSided`；无 UV / 贴图 / morph target |
| 确定性 | 相同输入逐字节相同（JSON 无时间戳/随机值） |

`v_shaped = v_template + shapedirs·betas`，`J = J_regressor·v_shaped`，
节点 translation = rest 父相对偏移，`IBM = T(−J)`（列主序存储），
根节点 translation = `J_rest[0] + trans`（npz 的 `trans` 不是骨盆世界坐标）。

## Worker 用法（工单 08）

```python
from worker.glb import GlbExportError, export_npz_to_glb

try:
    stats = export_npz_to_glb(
        "output/runs/<run_id>/motion.npz",
        "engine/flowhmr/assets/body_models/smplh/neutral/model.npz",
        "output/runs/<run_id>/motion.glb",
    )
except GlbExportError as exc:          # exc.code 直接映射到协议里的 error code
    ...
```

也可分两步（body model 可只加载一次）：

```python
from worker.glb import build_glb, load_body_model

model = load_body_model(model_path)            # 校验并缓存 6890×3×16 等数组
blob, stats = build_glb(model, motion_dict)    # npz 的 poses/trans/betas/mocap_framerate
```

`stats` 字段：`frames / fps / duration_seconds / vertices / triangles / joints /
glb_bytes / json_bytes / bin_bytes / max_influences / dropped_weight_mass /
animation / node_prefix / inplace`（`export_npz_to_glb` 额外带 `npz/model/out`）。

## 错误码（`GlbExportError.code`）

| code | 含义 |
|---|---|
| `body_model_missing` | `model.npz` 不存在（需接受 MANO 许可并放置，见 [`docs/setup.md`](../../docs/setup.md)） |
| `body_model_invalid` | 数组缺失/形状错/NaN/权重行和≠1/拓扑非法 |
| `unsupported_joint_count` | 不是 SMPL-H 52 关节（例如 SMPL-X 55） |
| `motion_invalid` | npz 缺键、`poses/trans` 形状不符、`num_frames` 不一致、NaN/Inf |
| `motion_missing` | `motion.npz` 不存在 |
| `skin_weights_invalid` | top-4 裁剪损失 > 1e-2（1%），或存在零权重顶点 |
| `write_failed` | 输出目录不存在或写入失败（原子写失败会清理临时文件） |

## CLI

```bash
.venv/bin/python -m worker.glb.npz_to_glb \
    --npz output/runs/<run_id>/motion.npz \
    --model engine/flowhmr/assets/body_models/smplh/neutral/model.npz \
    --out output/runs/<run_id>/motion.glb [--inplace] [--name motion] [--node-prefix SMPL_H]
```

成功时 stdout 输出一行 JSON stats，退出码 0；失败时 stderr 输出 `<code>: <message>`，
退出码 1（参数错误 2），不会留下半成品文件。

## 验证

```bash
# 0) 开发环境（Python 3.11 + numpy<2 + pytest，与 worker 运行时约束一致）
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python "numpy<2" pytest

# 1) 单测（合成 body model + 合成动作，无需 GPU/权重；含 numpy LBS 逐帧比对 < 1e-6 m）
.venv/bin/python -m pytest tests/ -q

# 2) Khronos glTF-Validator（可选依赖，0 errors / 0 warnings）
(cd tests && npm install)
.venv/bin/python -m pytest tests/ -q -k validator

# 3) Blender 无头验收（52 骨、52 顶点组、motion action、逐帧蒙皮误差 < 1e-5 m）
python tests/make_blender_fixture.py output/glb_check
blender -b --factory-startup --python-exit-code 1 \
    -P worker/glb/validate_glb_blender.py -- \
    output/glb_check/synthetic.glb --reference output/glb_check/reference.npz

# 4) 体积/耗时（155 帧真实 demo 动作 + 900 帧合成片段）
.venv/bin/python tests/bench_glb.py
```

真实权重到位（工单 05）后的实测：`npz_to_glb` 导出成功（151 帧 / 536,568 B /
`dropped_weight_mass = 6.407e-3`），Khronos validator **0 errors / 0 warnings**；
Blender 5.3 无头回读 PASS（52 骨骼 / 6890 顶点 / 52 顶点组 / `motion`），用裁剪后权重
生成的同源 reference 逐帧最大误差 7.38e-7 m。对应测试在真实 `model.npz` 缺失时自动 skip。

## 边界与已知限制

- 只支持 SMPL-H（52 关节）；姿势混合形状 `posedirs` 与上游一致地**不启用**（纯 LBS）。
- 权重每顶点最多 4 个影响：真实 SMPL-H 单顶点最多 8 个非零影响，导出器保留 top-4 并
  重归一化；丢弃质量上限 1e-2（真实模型实测最大 6.407e-3，顶点 1998；相对完整权重的
  最大顶点差约 4.24e-4 m）。超过上限会报 `skin_weights_invalid` 而不是静默变形。
- 无 UV/贴图/材质动画；脚部不自动贴地（与 FlowHMR 网页 viewer 语义一致）。
- 保留 root motion；`--inplace` 冻结 XZ、保留 Y。
- GLB 内嵌 SMPL-H 网格与 skinning weights，属非商业模型数据；v1 仅本机自用，
  对外分发前必须做许可评审（见 [`docs/setup.md` §许可](../../docs/setup.md#许可)）。
