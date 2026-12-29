# 实现纯 Python npz → GLB 导出器及测试

Type: task
Status: resolved
Blocked by: （无）

## Question

把调研原型落地为生产代码：输入 FlowHMR `motion.npz` + SMPL-H `model.npz`，输出带 skin 与关节动画的 GLB；要能在没有真实 body model 的 CI 里测试，并为 worker 提供稳定的 Python 接口。

## Acceptance Criteria

- 新增 `worker/glb/`（纯 Python，仅依赖 numpy + 标准库）：`smplh_glb.py`（核心：校验 body model、rest 几何、法线、top-4 权重、IBM、节点层级、动画、GLB 打包）、`npz_to_glb.py`（CLI：`--npz --model --out [--inplace] [--name]`，原子写）。
- 契约与 [`research/glb-export.md`](../research/glb-export.md) §1.3 一致：52 关节、米、Y-up、动画名 `motion`、材质 PBR 纯色、无 UV/贴图；输出可复现（同输入逐字节相同）。
- 测试 `tests/test_glb_export.py`：用合成 body model + 合成动作，断言 GLB 魔数/结构/52 关节/顶点与面数/动画时长 `(T-1)/30`，并用 numpy LBS 参考实现逐帧比对（< 1e-6 m）；可加 Khronos `gltf-validator`（npm 已可用）为可选断言。
- Blender 验收脚本：`blender -b --factory-startup -P ...` 导入 GLB 后逐帧蒙皮误差 < 1e-5 m，打印骨骼数/顶点组数/动画名。
- 接入真实 `engine/flowhmr/assets/body_models/smplh/neutral/model.npz` 后（工单 05 完成后）用一段真实 npz 导出并在 Blender 目视通过；这一步若尚未就绪，在 Answer 中标注依赖 05。
- `python -m pytest tests/` 通过；代码不 import torch（导出器可独立于推理环境运行）。

## Notes

- 参考实现：`research/probe/smplh_glb.py`（366 行）与 `research/probe/check_glb_blender.py`；坑列表见研究文档 §4.3、§5。
- 关键公式：`v_shaped = v_template + shapedirs·betas`；`J = J_regressor·v_shaped`；节点 translation = `J - J[parent]`；`IBM = T(-J)`（列主序）；根动画 translation = `J_rest[0] + trans`。

## Answer

导出器已实现并全部验证通过（除真实权重联调，见文末依赖）。研究原型 `research/probe/smplh_glb.py` 已生产化：
加校验、错误码、原子写、`--inplace`、可注入的动画名/节点前缀，并补 CLI 与两套验收（pytest + Blender）。

### 交付物

| 文件 | 内容 |
|---|---|
| [`worker/glb/smplh_glb.py`](../../../worker/glb/smplh_glb.py) | 核心：body model 读取/校验（含 sparse-pickle 兜底）、rest 几何、面积加权法线、top-4 权重、IBM、52 节点层级、四元数动画、GLB 打包 |
| [`worker/glb/npz_to_glb.py`](../../../worker/glb/npz_to_glb.py) | CLI：`--npz --model --out [--inplace] [--name] [--node-prefix]`，原子写，失败输出 `<code>: <message>`、退出码 1 |
| [`worker/glb/__init__.py`](../../../worker/glb/__init__.py) | worker 稳定接口：`build_glb / export_npz_to_glb / load_body_model / validated_*` + `GlbExportError.code` |
| [`worker/glb/validate_glb_blender.py`](../../../worker/glb/validate_glb_blender.py) | Blender 无头验收：结构（52 骨 / 52 顶点组 / `motion` action）+ 逐帧 LBS 比对、`--json`、失败退出码 1 |
| [`worker/glb/README.md`](../../../worker/glb/README.md) | 契约、worker 用法、错误码表、复现命令 |
| [`tests/test_glb_export.py`](../../../tests/test_glb_export.py) | 36 项断言（结构 / 几何 / 动画 / LBS / 确定性 / 错误路径 / CLI / 真实 demo 动作 / 可选 validator） |
| [`tests/glb_reader.py`](../../../tests/glb_reader.py)、[`tests/lbs_reference.py`](../../../tests/lbs_reference.py)、[`tests/synthetic.py`](../../../tests/synthetic.py) | 独立 GLB 解码 + 独立 numpy LBS 参考 + 同形状合成体模（6890/13776/52、≤4 影响、uint32 root 哨兵） |
| [`tests/make_blender_fixture.py`](../../../tests/make_blender_fixture.py)、[`tests/bench_glb.py`](../../../tests/bench_glb.py) | Blender 验收夹具生成；体积/耗时基准 |
| `tests/package.json` + `tests/validate_glb.cjs` | 可选 Khronos validator（npm `gltf-validator` 2.0.0-dev.3.10） |

契约与 `research/glb-export.md` §1.3 一致：52 关节、米、Y-up（零额外旋转）、动画名 `motion`、
PBR 纯色、无 UV/贴图/morph；唯一额外参数是 `--node-prefix`（默认 `SMPL_H`，供多段导出区分命名）。

### 验证（本机实测）

```bash
uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python "numpy<2" pytest
.venv/bin/python -m pytest tests/ -q                       # 36 passed（无 validator 时 35 passed, 1 skipped）
(cd tests && npm install)                                  # 可选 validator
.venv/bin/python tests/bench_glb.py                        # 体积/耗时 + demo 参考
node tests/validate_glb.cjs output/glb_bench/demo.glb      # {"errors":0,"warnings":0,"infos":0,"hints":0}
node tests/validate_glb.cjs output/glb_bench/long.glb      # 同上
python tests/make_blender_fixture.py output/glb_check
blender -b --factory-startup --python-exit-code 1 -P worker/glb/validate_glb_blender.py -- \
    output/glb_check/synthetic.glb --reference output/glb_check/reference.npz
blender -b --factory-startup --python-exit-code 1 -P worker/glb/validate_glb_blender.py -- \
    output/glb_bench/demo.glb --reference output/glb_bench/demo_reference.npz
```

结果（`output/glb_bench/`、`output/glb_check/`，均 gitignored 可重建）：

- **单测**：36 passed（1.5 s）。numpy LBS 往返（从 GLB 字节解码 → 重建节点动画 → 求值）逐帧最大误差
  < 1e-6 m；合成 8 帧与仓库真实 155 帧 demo 动作都覆盖。
- **Khronos glTF-Validator**：155 帧 `demo.glb` 与 900 帧 `long.glb` 均 **0 errors / 0 warnings / 0 infos / 0 hints**。
- **体积/耗时**（合成体模、与真实模型同形状）：
  - 155 帧（demo 真实动作）：**539,884 B / 0.012 s**（JSON 19,272 B）
  - 900 帧（30 s）：**1,171,720 B / 0.026 s**（JSON 19,348 B）
  - 与研究结论（539,888 B / 1,171,716 B）一致；耗时更低是四元数转换向量化。
- **确定性**：同输入重复构建逐字节相同；且在 Python 3.11 + numpy 1.26.4 与 Python 3.14 + numpy 2.5.5
  两个环境导出的 GLB sha256 完全一致（`b60416cc…d99cd`）。
- **Blender 5.3 无头回读**（Blender 内置 glTF 导入器）：
  - 合成夹具：52 骨 / 52 顶点组 / armature modifier / `motion` action / 0..7 帧（0.233 s），
    逐帧误差 **3.5e-7 ~ 4.5e-7 m**；
  - 真实 demo 动作：52 骨 / 52 顶点组 / `motion` / 0..154 帧（**5.133 s = 154/30**），
    逐帧误差 **5.4e-7 ~ 5.8e-7 m**（阈值 1e-5 m）。
- 代码不 import torch；`worker/glb/` 仅依赖 numpy + 标准库，可在推理环境外单独运行。

### 实现要点与坑（供后续维护）

- `motion.npz` 的 `trans` 不是骨盆世界坐标，根通道写 `J_rest[0] + trans`；`poses` 已烘焙 180° Y，GLB 不再旋转。
- 蒙皮网格节点放在 **scene 根**（避免 `NODE_SKINNED_MESH_NON_ROOT`）；IBM 列主序写入，测试从文件解码校验 `T(-J)`。
- `kintree_table` uint32 的 `4294967295` root 哨兵先 cast 再置 −1；官方 `model.npz` 若把 `J_regressor` 存成
  pickle 的 scipy 稀疏矩阵，`_dense()` 走 `toarray()/todense()` 兜底（有单测覆盖）。
- top-4 权重裁剪：丢弃质量 > 1e-3 直接报 `skin_weights_invalid`，否则 warning 并重归一化。
- Blender 5.x 的 glTF 导入器会额外建一个骨骼形状网格（`Icosphere`），验收脚本按 armature modifier 识别真蒙皮网格。
- 已知限制（写入 README）：无 UV/贴图、无 morph target（与上游 `use_pose_blending=False` 一致）、不自动贴地、保留 root motion。

### 仍待完成：真实 `model.npz` 联调（依赖工单 05）

本 checkout 的 `engine/` 为空、SMPL-H `model.npz` 缺失（MANO 许可），因此验收项
「接入真实 `engine/flowhmr/assets/body_models/smplh/neutral/model.npz` 导出并在 Blender 目视通过」**未执行**。
工单 05 完成后的动作（不需要改代码）：

1. `.venv/bin/python`（或 worker 的 venv）跑一次 `worker.glb.npz_to_glb`，真实 `motion.npz` 用
   `engine/flowhmr/.../model.npz`；
2. 先用真实 model 打印 `(weights > 0).sum(axis=1).max()` 确认 ≤4 影响（研究文档 §5.2 的待办）；
3. 用 `tests/lbs_reference.py` 对同一 npz 生成参考，再跑上面的 Blender 命令做逐帧比对与目视验收（朝向 +Z、贴地、体型）。

## Follow-up（2026-12-06，工单 05 冒烟时）

真实 `model.npz` 到位后联调发现两处只在真实权重下出现的问题：单顶点最多 8 个非零影响导致 top-4 裁剪超阈值被拒（顶点 1998 丢 6.4e-3），以及零权重 padding 槽位产生 63 条 `ACCESSOR_JOINTS_USED_ZERO_WEIGHT` 警告。
本单的 0/0 验证是用合成体模做的，结论对真实数据不成立。已登记为工单 [`12-glb-real-model-compat.md`](12-glb-real-model-compat.md)。

**已由工单 12 修复**：保留 top-4 并重归一化，丢弃质量上限调到 `1e-2`，零权重 padding 槽位关节号写 0；
真实权重导出 validator 0 errors / 0 warnings，Blender 回读 PASS。详见
[`docs/adr/0003-glb-skinning-top4.md`](../../../docs/adr/0003-glb-skinning-top4.md) 与 `worker/glb/README.md`。
