# 视频 → GLB 骨骼动画：v1 导出实现路线调研

> 调研对象：本仓库 `mocap_studio`（vendored FlowHMR 快照 `FlowHMR/`，commit `269e76ca`）二次开发，目标 v1：
> React 网页上传视频 → Rust 后端 → FlowHMR(Python/PyTorch, RTX 4090) 推理 → 产出可下载的 `.glb`
> （glTF 2.0，SMPL-H 骨架 + 蒙皮网格 + 30 fps 动画）。
>
> 调研日期：2026-12-05。所有"实测"数字均在本机（Arch Linux / RTX 4090 / Blender 5.3.0 / Python 3.14 + numpy 2.5.5 系统解释器）跑出，
> 复现脚本见本文 §9 与 `.scratch/video-to-glb-v1/research/probe/`。
>
> **限制**：SMPL-H 模型（`FlowHMR/assets/body_models/smplh/neutral/model.npz`，约 84 MB，
> 见 `mocap_studio.prewipe-backup/LOCAL_SETUP.md`）当前不在本 checkout 中，因此所有端到端数值验证使用
> **与 SMPL-H 数组形状完全相同的合成 body model**（6890 顶点 / 13776 三角面 / 52 关节 / `weights` 每顶点 ≤4 影响）。
> 导出算法与体积/耗时与真实模型一致；只有"人体看起来像不像人"无法在本机验证。

---

## 0. TL;DR（结论先行）

1. **v1 推荐：纯 Python（仅 numpy）+ 手写 glTF 2.0 / GLB 单文件导出器**，放在 `FlowHMR/` 之外，
   输入 = 推理产出的 `motion.npz` + `smplh/neutral/model.npz`，输出 = 带 52 关节 skin + 逐帧关节旋转 + 根位移的 GLB。
   不需要 Blender、不需要 FBX SDK、不需要 Node、不需要浏览器，**0.17 s / 30 s 视频**。
2. **正确性已双重验证**：本机原型写的 900 帧 GLB 通过 Khronos `gltf-validator` **0 errors / 0 warnings / 0 infos / 0 hints**；
   Blender 5.3 无头导入后逐帧蒙皮顶点与 numpy LBS 参考值最大误差 **9.8 × 10⁻⁷ m**（float32 精度极限）。
3. **体积/性能实测**（6890 顶点、52 关节、30 fps）：155 帧（网页 demo）= **540 KB / 0.037 s**；
   900 帧（30 s）= **1.12 MB / 0.172 s**；JSON 头仅 ~19 KB。对比现有网页 viewer 的 float16 顶点流
   （155 帧 = 6.4 MB，`FlowHMR/tools/web/server.py:526`）：**GLB 小 12 倍**。
4. **不推荐把 Blender 无头（bpy）当 v1 主路径**：本机实测可行（Blender 5.3.0，`--factory-startup` 下
   glTF add-on 默认启用），但 30 s 片段要 ~1.5–9 s、多一个 276 MB 运行时依赖、并踩到 6 个隐蔽坑；
   更适合当**验收工具**。
5. **已验证的 BVH 链路**（`mocap_studio.prewipe-backup/tools/npz_to_bvh.py` → Blender → 导出）**可以低成本改造成 GLB**
   （本机实测 900 帧 1.54 s / 1.16 MB / 精度 6.7 × 10⁻⁵ m，validator 0 error + 1 warning），
   但比纯 Python 多一层 Blender 依赖与若干格式/绑定坑（§4.3），仅在"团队更信任 Blender 导出器"时作为备选。
6. **唯一硬阻塞风险是许可与模型文件**：没有 `model.npz` 就无法导出（网格/关节/权重全部来自它）；
   SMPL-H 与 FlowHMR 权重均为非商业研究许可；GLB 内嵌 `weights`（模型数据）与 shaped 网格，
   **公开分发 GLB 前必须确认许可**。

---

## 1. v1 推荐实现路径（可直接开工）

### 1.1 模块划分（新代码全部在 `FlowHMR/` 之外，遵守 AGENTS.md）

```text
tools/glb/                       # 新增，纯 Python，仅依赖 numpy（+ 标准库）
├── smplh_glb.py                 # 导出器核心：body model + npz -> GLB bytes（~300 行）
├── npz_to_glb.py                # CLI 包装：--npz --model --out [--inplace] [--fps] [--name]
└── validate_glb_blender.py      # 验收脚本（在 Blender 里跑，见 §7）
tests/test_glb_export.py         # 单测：numpy LBS 参考 + 结构/尺寸断言（CI 可跑）
```

- **不要**修改 `FlowHMR/`（vendored 快照）；导出器只消费它产出的 `.npz`。
- 参考实现（本调研已写并验证）：`.scratch/video-to-glb-v1/research/probe/smplh_glb.py`（366 行，含注释）。

### 1.2 调用点（二选一，推荐 A）

**A. 在 Python 推理 worker 内直接调用（推荐）**：FlowHMR 已经在一个 Python 进程里跑完推理并写
`motion.npz`（`save_fbx()`，`FlowHMR/flowhmr/pipeline/v2m_inference.py:262`）。在它写出 npz 之后、同一个进程里
再调 `build_glb()` 落盘 `motion.glb`：零额外进程、0.2 s、可复用已加载的 body model 数组。

**B. Rust 后端 spawn 一个短进程**：`/path/to/venv/bin/python tools/glb/npz_to_glb.py --npz ... --out ...`，
退出码非 0 即失败。好处是与推理进程解耦；代价是必须固定 venv python 路径（本机环境见 `prewipe-backup/LOCAL_SETUP.md`：
Python 3.11 + uv venv、numpy<2）。

两种方式都建议：临时文件写完后 `os.replace()` 原子落盘；失败时删除半成品；写入前 `np.isfinite` 校验全部输入。

### 1.3 接口契约

| 项 | 值 |
|---|---|
| 输入 1 | `motion.npz`：`poses (T,156)` 或 `(T,52,3)`、`trans (T,3)`、`betas (1,16)`、可选 `mocap_framerate`（30）、`num_frames`、`gender` |
| 输入 2 | `smplh/neutral/model.npz`（MANO 许可，见 §5.10） |
| 输出 | GLB：`asset.version="2.0"`、1 个 `skin`（52 joints）、1 个 mesh primitive（6890 顶点/13776 三角面）、1 个 animation、材质为纯色 PBR |
| 命名 | 动画建议 `"motion"`；节点名用 SMPL-H 语义名（`Pelvis`/`L_Hip`/...，取自 `FlowHMR/flowhmr/core/export/fbx_utils.py:27`） |
| 单位/坐标系 | 米、Y-up、角色正面 +Z（与 npz 完全一致，**不做任何额外旋转**，见 §2.5） |
| 确定性 | 同输入 → 逐字节相同（JSON 中不放时间戳/随机值），便于缓存与回归比对 |

### 1.4 可选参数（v1 建议只做 2 个）

| 参数 | 作用 |
|---|---|
| `--inplace` | 冻结根节点 XZ（保留 Y），得到原地动画；与 `prewipe-backup/tools/npz_to_bvh.py:100` 的 `--inplace` 语义一致 |
| `--name NAME` | 覆盖动画/nodes 前缀（默认 `motion`），多人/多段导出时区分 |

（`--no-normals`/`--fps`/`--ground` 留到 v1.1；`--fps` 只应允许 30，因为 FlowHMR 只在 30 fps 语义下训练。）

---

## 2. 已核实的本地事实（代码级）

### 2.1 npz 是唯一稳定产物

`FlowHMR/flowhmr/pipeline/v2m_inference.py:262` `save_fbx()`：

- `rot6d (1,T,52,6)` → `rot6d_to_rotation_matrix` → `rotation_matrix_to_angle_axis` → `poses (T,52,3)`（float32）
- 保存前调用 `_rotate_smplh_params_y180()`（`:244`）：`R_root ← R_y180 · R_root`、`trans ← R_y180 · trans`
  —— **180° 绕 Y 的旋转已经烘焙进 npz**，这正是后续 glTF/FBX 不需要再转坐标的原因。
- 写出键：`poses / betas / trans / Rh (=poses[:,0]) / mocap_framerate=30 / num_frames / gender="neutral"`；
  条件键：`foot_contacts (T,4)`、`local_joints_positions`、`smooth_root_pos`、`pelvis_world`（`:292-301`）。
- 之后 `try: from flowhmr.core.export.smplh2fbx import SMPLH2FBX except ImportError: return`（`:308-313`）
  —— **FBX 是可选产物，npz 永远写出**。本机 `fbxsdkpy` 不可安装（仅 Python 3.10 轮子、托管在
  gitlab.inria.fr，见 `prewipe-backup/LOCAL_SETUP.md` §3.2），所以 FBX 路线在本环境不可行。
- 网页 demo 产出的真实 npz 形状（`FlowHMR/data/rendering_data/examples/motions/flowhmr_demo.npz`）：
  `poses (155,156) float32 / betas (1,16) / trans (155,3) / mocap_framerate 30 / gender neutral / num_frames 155`，无额外键。
- npz 中 `trans` **不是**骨盆世界坐标，而是"骨盆世界坐标 − rest 骨盆位置"：
  `FlowHMR/flowhmr/core/motion/motion_rep.py:151-153` 明确注释
  “SMPLH `trans` is NOT the pelvis world position. The actual pelvis world position = keypoints3d[:,:,0,:] (FK joint 0 + trans)”。
  → **GLB 根节点平移必须写 `J_rest[0] + trans`**（本文 §3.6）。

### 2.2 现有 FBX 导出算法可以逐行当作 GLB 蓝本

`FlowHMR/flowhmr/core/export/smplh2fbx.py:142` `convert_npz_to_fbx()`：

| 步骤 | 上游做法 | 对应 glTF 写法 |
|---|---|---|
| rest 网格/关节 | `get_offsets_from_beta`（`:76`）：`v_shaped = v_template + blend_shapes(betas, shapedirs)`，`J = J_regressor · v_shaped`，`offsets[1:] = J[1:] - J[parents[1:]]` | mesh POSITION = v_shaped；关节节点 translation = offsets |
| 缩放 | `scale = 100.0`（`:151`，米→厘米，FBX 惯例） | glTF 单位是米 → **scale = 1** |
| 骨架 | `build_skeleton_nodes`（`fbx_utils.py:241`）创建 52 个骨骼节点，`parents` 来自 `kintree_table` | 节点树（§3.7） |
| 蒙皮 | `apply_skinning`（`fbx_utils.py:277`）：每骨一个 cluster，`weights` 取 model.npz 的 `weights`，bind pose = rest 全局变换 | `skin.joints` + `inverseBindMatrices` |
| 动画 | 根节点 `LclTranslation = rest_offset[0]*scale + trans`（`:199`）；每骨 `LclRotation` = poses 轴角转矩阵再转欧拉（`:204`） | pelvis 节点 translation = `J_rest[0]+trans`；每骨 rotation = poses 轴角转四元数 |
| 绑定姿态 | `_store_bind_pose`（`fbx_utils.py:321`） | IBM = `T(-J_rest)`（§3.4） |

**注意**：FBX 的节点局部变换与 glTF 完全同构（`M = T · R · S`，子节点继承父节点），
所以 SMPL 的 LBS 逐关节“局部旋转 + 父级偏移”可以 1:1 搬到 glTF 节点 TRS，无需换基（这正是 Skeleton 定义：
`FlowHMR/flowhmr/core/bodymodels/lbs_function.py:73` `batch_rigid_transform` 的 `rel_joints` + `remat` 与 FBX 的
`LclTranslation`/`LclRotation` 一一对应）。

### 2.3 网格/骨架/权重的数据来源

`FlowHMR/flowhmr/core/bodymodels/smpl_skeleton.py`：

| 内容 | 位置 | 说明 |
|---|---|---|
| 52 关节名 | `:57` `joints_name`（22 身体 + 30 手） | 名字仅用于 GLB 节点命名 |
| `SMPLSkeleton`（24/52 关节 FK） | `:285`，`:328 forward` | 返回 `keypoints3d / j_shaped / transforms` |
| `SMPLMesh`（含网格+权重） | `:360` | 读 `model["f"]`（面）、`model["weights"]`（`:381`，`(6890,52)`）、`posedirs` |
| 前向 | `:387 forward` | 调 `lbs(..., use_pose_blending=False)`（`:429`、`:442`） |
| `lbs` | `lbs_function.py:140` | `v_shaped → pose blend(禁用) → batch_rigid_transform → W·A` |

**关键事实：FlowHMR 的网格前向显式关闭 pose blend shapes（`use_pose_blending=False`）**，
所以“网页 viewer 里看到的网格”= 纯 LBS；FBX 导出也是纯 LBS。**因此 GLB 只需要关节动画 + skin，完全不需要 morph targets，
且与现有 viewer/FBX 逐顶点一致。** 如果将来上游打开 posedirs，GLB 需同步（glTF 只能用 459 维 morph target 动画表达，代价巨大，不建议）。

### 2.4 现有"有网格无蒙皮"的网页做法（体积对照）

`FlowHMR/tools/web/server.py:526` `export_mesh_sequence()`：对每帧跑 SMPL 前向（分块 64 帧），
把 `vertices` 转 **float16** 写入 `vertices.bin`、`faces` 写入 `faces.bin`，并返回
`fps=30, up_axis="y", bbox_min/max, root_trajectory`（`:560-563`）。注释明确：
“No ground alignment: Y=0 is the floor and the model's root height is shown as-is”（`:529`）。

体积：155 帧 × 6890 × 3 × 2 B = **6.4 MB**（float16）vs GLB **0.54 MB** → GLB 小一个数量级，且自带骨架/动画。

### 2.5 坐标系与朝向（实测证据，非文档推断）

| 证据 | 内容 | 结论 |
|---|---|---|
| E1 代码 | FlowHMR trainer 注释 `j3d = ... # y-up`（`flowhmr/trainer/v2m_trainer_grpo.py:285`）；`export_mesh_sequence` 返回 `"up_axis": "y"`（`server.py:560`）；FBX 导出直接原样写坐标（无轴向转换，`smplh2fbx.py:178-186`） | npz 空间 = **Y-up、米** |
| E2 轨迹 | demo npz：`trans.y ∈ [1.096, 1.225]`（直立人体高度量级），XZ 从 (0,0) 走到 (0.37,0.57)；根 yaw ∈ [9.6°, 33.8°]；运动帧速度方向与"根 yaw 朝向"的中位夹角：假设模型面朝 **+Z** 时 `median cos = +0.65`（48% 帧 >0.7），假设朝 −Z 时 `−0.65` | npz 空间角色正面 ≈ **+Z** |
| E3 截图 | `FlowHMR/assets/web_demo.png`（网页 demo）：three.js 相机 `(2.6,1.6,3.6)` 看向 `(0,0.9,0)`（`tools/web/static/js/viewer.js:53-55`），viewer 直接把 npz 顶点塞进 BufferGeometry、无额外旋转，画面里角色**正面朝相机** | 同上，正面 ≈ +Z |
| E4 推导 | `_rotate_smplh_params_y180` 已把模型原始输出的"背对"翻转成 +Z（这正是它存在的原因） | **glTF 里不要再加任何 Y 旋转** |

> 风险提示：E2/E3 是"高置信但非证明"。v1 验收时必须对一条真实片段目视确认朝向（§6.4）。

---

## 3. 推荐数据流：npz → skin + 关节动画 GLB

记号：`V=6890`，`J=52`，`F=T` 帧；`betas ∈ R^16`；全部 float64 计算、float32 落盘。

### 3.1 rest 网格 / rest 关节 / 局部偏移（bind pose）

```python
# model = np.load("smplh/neutral/model.npz", allow_pickle=True)
#   v_template (6890,3), shapedirs (6890,3,16), J_regressor (52,6890),
#   weights (6890,52), kintree_table (2,52), f (13776,3)
parents = model["kintree_table"][0].astype(np.int64); parents[0] = -1   # 根原来是 4294967295 或 0
nb = min(len(betas), model["shapedirs"].shape[-1])
v_shaped = model["v_template"] + np.einsum("l,mkl->mk", betas[:nb], model["shapedirs"][:, :, :nb])
J = model["J_regressor"] @ v_shaped                 # (52,3) rest 关节世界坐标
offsets = J.copy(); offsets[1:] -= J[parents[1:]]   # (52,3) 每关节相对父关节的平移
```

- **bind pose = SMPL-H 的 T-pose + betas 体型**（不是每帧第一帧，也不是 A-pose）。
- `v_shaped` 直接写入 `POSITION`（米）。**不要**再平移或旋转。
- `offsets` 写入关节节点 `translation`；根节点（Pelvis）的静态 translation 也是 `offsets[0] = J[0]`。

### 3.2 蒙皮权重

```python
W = model["weights"]                    # (6890,52)，每行和 = 1
n_inf = (W > 0).sum(axis=1).max()       # 先测量：SMPL 系一般 <= 4，但要用真实文件确认
assert n_inf <= 4, f"需 top-4 裁剪（当前最多 {n_inf} 影响）"   # JOINTS_0/WEIGHTS_0 只放 4 个
# 若 >4：每行取最大 4 个、重新归一化；丢弃质量打进日志（应 < 1e-3）
```

- `JOINTS_0`：`componentType = 5121 (UNSIGNED_BYTE)`，`type="VEC4"`，越界填 0、`WEIGHTS_0` 填 0。
- `WEIGHTS_0`：`5126 (FLOAT)` `VEC4`（也可用 normalized `UNSIGNED_SHORT` 省一半体积，v1 不必）。
- 若权重矩阵是稀疏/`scipy.sparse`（官方 `model.npz` 可能以 pickle 存稀疏矩阵，
  smplx 的 `to_np` 也专门处理 `.todense()`，见 `smplx` 源码），先 `todense()`；读取用 `allow_pickle=True`。
- `kintree_table[0][0]` 在官方模型里是 `4294967295`（uint32 的 −1 哨兵），**必须**先 cast 再置 −1，
  上游 `SMPLSkeleton.register_parents`（`smpl_skeleton.py:288-298`）就是这么做的。

### 3.3 每帧局部旋转 → 四元数

```python
R_tj = rodrigues(poses[t, j])            # (3,3)，SMPL 局部关节旋转（与 batch_rigid_transform 完全一致）
q_tj = quat_xyzw(R_tj)                   # glTF 四元数顺序 (x,y,z,w)
q_tj = sign_continuous(q_tj, axis=0)     # 相邻帧 dot<0 时取反，保证 LINEAR slerp 走短弧（可选但推荐）
```

- `poses` 形状 `(T,156)` 或 `(T,52,3)`；`Rh` 与 `poses[:,0]` 相同，不用单独处理。
- glTF 规范要求 rotation 输出为**单位四元数**、`LINEAR` 采样时按 **slerp** 插值，且实现会自行处理 `dot<0` 取反
  （glTF 2.0 规范 Animations / Interpolation 节），所以符号连续只是稳妥优化。
- **不要**把四元数换成欧拉角（FBX 那样做是为了 FBX 曲线格式；glTF 直接四元数更准且不会万向锁）。

### 3.4 inverseBindMatrices

SMPL 的 rest 全局变换（所有局部旋转 = 单位）就是 `T(J_j)`，所以：

```python
IBM_j = inverse(T(J_j)) = [[I, -J_j],[0,1]]      # 4x4
# glTF 矩阵列主序：把 4x4 转置后按 16 个 float32 连续写（MAT4 元素 64 B）
```

> 易错点：glTF 的 `MAT4` 是**列主序**（规范：“The matrix elements are stored in column-major order”）。
> 平移量必须落在第 13/14/15 个 float（即转置后的最后一行）——写反会让整条骨架绑定错位。

### 3.5 根位移放置

SMPL：`world_pelvis = J_rest[0] + trans`（§2.1 的 `motion_rep.py:151-153`）。glTF 节点 `translation` 是**绝对**局部平移，
所以直接让 **Pelvis 节点的 translation 动画通道 = `J[0] + trans[t]`**（其 rest translation 同样为 `J[0]`）：

```python
root_track = (J[0][None, :] + trans).astype(np.float32)     # (T,3)
```

等价写法（也可，二选一）：加一个 `Armature` 父节点只负责 `trans`，Pelvis 节点只放 `J[0]`；
本文推荐**单级 Pelvis 通道**（少一个节点、与验证过的实现一致）。

- 需要"原地动画"时：`trans[:, [0,2]] = trans[0, [0,2]]`（保留 Y 高度），与 `npz_to_bvh.py --inplace` 一致。
- 不需要 root motion 的下游（如某些游戏引擎）可以后续自行剥 XZ；v1 默认保留（信息不丢）。

### 3.6 节点层级与 skin

```
scene: [ node_Armature(0), node_mesh(53) ]
node 0  "SMPL_H"（Armature，无 TRS）= children [1]
node 1  "Pelvis"    T=offsets[0]  R=anim  children=[1+c for c where parents[c]==0]
...
node 52 "R_Thumb3"  T=offsets[51] R=anim
node 53 "SMPL_H_body" mesh=0 skin=0        # 放在 scene 根，避免 NODE_SKINNED_MESH_NON_ROOT 警告
skins[0] = { joints=[1..52], skeleton=1, inverseBindMatrices=acc }
```

- glTF 规定“被蒙皮的 mesh 不使用实例化节点的全局变换”（glTF 2.0 规范 Skins 节），把它放在根节点可让所有 validator/DCC 都满意。
- `skeleton` 可选（指向 Pelvis）；写上更利于 DCC 显示。

### 3.7 动画采样

```python
times = (np.arange(F, dtype=np.float32) / fps)          # fps=30；glTF 时间是秒
# input  accessor: SCALAR float32, count=F, 必须带 min/max
# output accessor: VEC4 float32, count=F, path="rotation"
# 每关节一个 sampler+channel（52 条 rotation）+ 1 条 Pelvis translation = 53 channels
animations[0].name = "motion"
sampler.interpolation = "LINEAR"
```

- 动画时长 = `(F-1)/30` 秒；第一帧 t=0、最后一帧 t=(F-1)/30。**不要**让时间从 1/30 开始（Blender 路线会这样，见 §4.3）。
- 所有帧都写关键帧（30 fps，900 帧 = 1.1 MB 的一半是旋转数据）；v1 不做减帧。
  后续可加：按误差阈值稀疏化（three.js `KeyframeTrack.optimize()` 思路）、旋转用 normalized 16-bit（规范允许）→ 可再省 ~50%。

### 3.8 法线 / 材质 / UV / morph

| 项 | v1 决定 | 理由 |
|---|---|---|
| `NORMAL` | **导出**：对 `v_shaped + faces` 做面积加权顶点法线。没有 NORMAL 时规范要求客户端算 flat 法线（人体会呈多面体） | 平滑外观，+82 KB |
| `TANGENT`/`TEXCOORD_0` | 不导出 | 没有 UV 模板（需要 `smplh/textures/male_smplh.obj`，本机同样缺失）；纯色材质不需要 |
| 材质 | 1 个 `pbrMetallicRoughness`：baseColor ~(0.78,0.72,0.66,1)，metallic 0，roughness 0.85，`doubleSided: true` | 网页 viewer 也是无贴图蓝紫色人体 |
| morph targets | 不导出 | FlowHMR 关闭 posedirs（§2.3）；加 459 维 morph + 动画得不偿失 |
| 未使用顶点 | 无（SMPL 面覆盖全部 6890 顶点） | 若用合成/裁剪模型要注意某些导入器会丢弃未引用顶点 |

### 3.9 完整的 JSON / 二进制片段（最小示意）

```jsonc
{
  "asset": {"version": "2.0", "generator": "mocap_studio"},
  "scene": 0, "scenes": [{"nodes": [0, 53]}],
  "nodes": [
    {"name": "SMPL_H", "children": [1]},
    {"name": "Pelvis", "translation": [0.0, 0.95, 0.0], "children": [2, 3, 4]},
    /* ... 51 more joint nodes，每个带 translation = rest offset ... */
    {"name": "SMPL_H_body", "mesh": 0, "skin": 0}
  ],
  "meshes": [{"name": "SMPL_H", "primitives": [{
     "attributes": {"POSITION": 0, "NORMAL": 1, "JOINTS_0": 2, "WEIGHTS_0": 3},
     "indices": 4, "mode": 4, "material": 0}]}],
  "skins": [{"name": "SMPL_H_skin", "skeleton": 1, "joints": [1,2,3, /*...*/ 52],
             "inverseBindMatrices": 5}],
  "animations": [{"name": "motion",
    "samplers": [{"input": 6, "output": 7, "interpolation": "LINEAR"}, /* ... 53 ... */],
    "channels": [{"sampler": 0, "target": {"node": 1, "path": "rotation"}}, /* ... */
                 {"sampler": 52, "target": {"node": 1, "path": "translation"}}]}],
  "materials": [{"name": "SMPL_H_skin", "pbrMetallicRoughness": {
      "baseColorFactor": [0.78, 0.72, 0.66, 1.0], "metallicFactor": 0.0,
      "roughnessFactor": 0.85}, "doubleSided": true}],
  "bufferViews": [/* ... */], "accessors": [/* ... */],
  "buffers": [{"byteLength": 1152344}]
}
```

GLB 容器（规范 §GLB，已核对 Khronos 规范源码）：

```
12 B header : magic 0x46546C67 "glTF" | version=2 | totalLength
then  chunk: uint32 chunkLength | uint32 chunkType=0x4E4F534A "JSON" | JSON (空格补齐到 4 字节倍数)
then  chunk: uint32 chunkLength | uint32 chunkType=0x004E4942 "BIN\0" | BIN (\\0 补齐到 4 字节倍数)
```

实现要点：`json.dumps(..., allow_nan=False)`；每个 bufferView 的 `byteOffset` 4 字节对齐；
顶点属性 accessor 的 `byteOffset` 必须 4 字节对齐（`JOINTS_0` 用 ubyte 时给 bufferView 加 `byteStride: 4`）；
`POSITION` 与动画 `input` accessor 必须写 `min/max`；`bufferView.target` 写 `34962`（ARRAY_BUFFER）/`34963`（ELEMENT_ARRAY_BUFFER）。
（参考实现按上述写法实测 validator 0 error / 0 warning / 0 info / 0 hint，见 §6.1。）

### 3.10 错误处理与边界

| 情况 | 处理 |
|---|---|
| `poses` 关节数 ≠ 52 | 报错（v1 只支持 SMPL-H 52；SMPL-X 55 是另一条路） |
| `mocap_framerate` 缺失 | 默认 30；若存在且 ≠30 → 按该值写 times（但 FlowHMR 只会是 30） |
| `F == 1` | 允许（单帧动画），times=[0] |
| 任何 NaN/Inf | 导出前整体 `np.isfinite` 校验，失败则 400 |
| `betas` 多于 shapedirs 维度 | 截断（`nb = min(...)`），与上游 `SMPLMesh.forward` 一致（`smpl_skeleton.py:407-410`） |
| model.npz 缺失 | 明确错误码（例如 `body_model_missing`），前端提示需接受 MANO 许可后放置文件 |
| GLB > 4 GB | 不可能（30 s ≈ 1 MB），但保留检查 |

---

## 4. 方案对比（a–f，含本机实测）

### 4.1 对比总表

| 方案 | 正确性 | 部署依赖 | 30 s 片段体积 | 30 s 片段耗时 | 维护成本 | 结论 |
|---|---|---|---|---|---|---|
| **(a) 纯 Python 手写 GLB（numpy）** | **已实测：validator 0/0/0/0；Blender 逐帧误差 9.8e-7 m** | **仅 numpy**（推理环境已有） | **1.12 MB** | **0.17 s** | **~300 行，逻辑全掌握** | ✅ **v1 采用** |
| (b) Blender headless bpy 直接建骨架+蒙皮+导出 | 可行；本机 Blender 5.3.0 实测导出成功，validator 0 error / 1 warning | Blender（276 MB）+ subprocess | 1.76 MB（flat 着色）/ **1.15 MB（smooth，实测）** | 8.5 s（逐帧 keyframe_insert 建动画；含导出 1.3 s） | bpy 版本漂移 + 6 个坑（§4.3） | ⚠️ 只当验收工具 |
| (c) 移植 FBX 导出 + 转 GLB | 蓝本成熟 | **fbxsdkpy 本环境装不上**（Py3.10 轮子、Inria GitLab，见 `LOCAL_SETUP.md`）→ 还需要再转 GLB | — | — | 双转换链路 | ❌ 直接排除 |
| (d) 前端 three.js `GLTFExporter` 浏览器生成 | 派生项目已验证（`retarget-export.js:123`） | 需要把 rest 网格/权重/动画下发浏览器（或整段顶点流），JS 运行时 | 与 (a) 同量级 | 浏览器端 + 下载要等 JS 计算 | 前端/后端职责错位；API 用户拿不到文件 | ❌ 不建议 |
| (e) gltf-transform / node | 正确（官方库） | 额外 Node 运行时 | 同 (a) | 同 (a) | 仍要自己写 skin/IBM/动画缓冲，只多了容器封装 | ❌ 收益不抵依赖 |
| **(f) npz→BVH→Blender(导入 BVH+建蒙皮网格)→导出 GLB** | 已实测：validator 0 error/1 warning；LBS 误差 **6.7e-5 m**（BVH 文本 6 位小数导致） | 复用已有的 `npz_to_bvh.py`（scipy，环境已有）+ **Blender** | 1.16 MB | **1.54 s**（+Blender 启动 0.36 s；BVH 文本 1.44 MB） | 已有 158 行 BVH 写出器 + 新增 ~120 行 bpy 脚本；7 个坑（§4.3） | 🔶 备选，或作为"顺手多给一个 .bvh" |

### 4.2 为什么 (a) 胜出

1. **零新增运行时依赖**：FlowHMR 推理环境已有 numpy；不装 Blender/Node/FBX SDK。
2. **最快**：0.17 s/30 s 片段，比 Blender 路线快 10–50 倍；可在推理 worker 内直接完成。
3. **最小**：1.12 MB（GEOMETRY 389 KB + 旋转 749 KB + JSON 19 KB）。与"Blender 导出 + smooth 着色"的 1.15 MB 基本持平，
   但比 Blender 默认导出（flat 着色、顶点 3 倍化）的 1.76 MB 小 35%；比现有 float16 顶点流小 ~12 倍。
4. **确定性/可测试**：字节级可复现；已有 numpy LBS 参考实现，可在 CI 里做"数学等价"测试。
5. **完全可控**：坐标/单位/命名/时间轴全部显式，不会被导出器默认值改变；踩坑点都在自己的 300 行里。
6. **已验证**：Khronos validator + Blender 独立实现双重校验（见 §7、§10）。

### 4.3 Blender 路线实测与坑（若团队坚持用）

本机证据：`/usr/sbin/blender` = **Blender 5.3.0**（2026-11-11 build）。
`blender -b --factory-startup --python-expr "import bpy, addon_utils; print(addon_utils.check('io_scene_gltf2'))"`
→ **`(True, True)`**（glTF 内置 add-on 在 `--factory-startup` 下默认启用，导入/导出 operator 均可用；
导出 operator 有 116 个属性，含 `export_format/export_animations/export_yup/export_skins/
export_anim_slide_to_zero/export_optimize_animation_size/export_force_sampling/export_def_bones`）。
`blender -b --factory-startup --python-expr "pass"` 启动耗时 **0.36 s**；`/usr/share/blender` 占 **276 MB**。

实测踩到的坑（全部在本机复现并已定位解决方案）：

| # | 坑 | 现象 | 解决 |
|---|---|---|---|
| 1 | **骨骼列表顺序 ≠ 关节索引** | `arm.data.bones[j]` 是按层级遍历顺序，不是 model 的 0..51；用它建顶点组会把权重挂错骨头，误差 ~3 m | 用权威关节名列表 `flowhmr/core/export/fbx_utils.py:27` 映射，或按 BVH 骨骼名匹配 |
| 2 | **BVH 导入器做了 Y-up→Z-up 转换** | Blender 5.3 的 `import_anim.bvh` 把根骨头放到 `(x,-z,y)`；蒙皮网格必须建在同一空间 | 网格坐标同步转换；`import_anim.bvh` 也有 `axis_forward/axis_up/rotate_mode` 属性可试（未逐项验证） |
| 3 | **BVH 根节点 position 通道是绝对坐标** | 根 `OFFSET` 只决定 rest 位置，动画位置通道被当作绝对世界坐标；写 `trans` 会丢骨盆高度（误差 0.95 m） | 根通道写 `J_rest[0] + trans`（与 `npz_to_bvh.py` 现有实现一致：`root_pos = trans + joints[0]`） |
| 4 | **动画时间从 1/30 开始** | 默认导出把第 1 帧映射成 t=1/30，t=0 处是夹紧的首帧，时长 2.0 s 而非 1.9667 s | 导出时加 `export_anim_slide_to_zero=True`（实测后 min=0, max=(F−1)/30） |
| 5 | 默认 flat 着色导致顶点 3 倍化 | 155 帧 1.13 MB（20670 顶点） | `poly.polygons.use_smooth = True` |
| 6 | 蒙皮网格挂在 Armature 下 | validator 1 warning `NODE_SKINNED_MESH_NON_ROOT` | 把 mesh 节点放到 scene 根（glTF 会忽略其自身变换） |
| 7 | **bind 空间与 rest 骨盆位置必须一致**（BVH 路线） | 复用现有 `npz_to_bvh.py`（根 `OFFSET 0`，rest 骨盆在原点）时，若把网格按 `v_shaped`（骨盆在 `J[0]`）建，蒙皮整体错位 ~0.95 m 且随根旋转 | 二选一：① 网格建在 `v_shaped - J[0]`；② 改 BVH 写出器：根 `OFFSET = J[0]`、位置通道 = `J[0] + trans`（本调研探针用②，实测 rest 骨盆与动画均正确） |

### 4.4 BVH 路线（f）的改造清单（若选它）

已有资产（`mocap_studio.prewipe-backup/`，上次尝试已验证）：

- `tools/npz_to_bvh.py`（158 行）：SMPL-H 52 关节、Y-up、米、`Zrotation Xrotation Yrotation` 通道、
  根 `OFFSET 0` + 位置通道 = `trans + J_rest[0]`；`LOCAL_SETUP.md` 记录 FK 往返误差 **0.0009 mm**。
  > 这个"根 OFFSET 0"约定让 Blender 里 armature 的 rest 骨盆位于原点（见 §4.3 坑 #7）：
  > 要么网格按 `v_shaped - J[0]` 建，要么把根 `OFFSET` 改成 `J[0]` 并把位置通道写成 `J[0] + trans`。
  > 后者导出的 GLB bind pose 更自然（rest 骨盆 = SMPL rest 骨盆），本调研探针采用后者。
- `tools/bvh_to_fbx.py`（62 行）：`blender -b --factory-startup -P` 导入 BVH → 导出 FBX。

改造成 GLB 需要新增一个 bpy 脚本（本调研已写并跑通，~120 行，见 `probe/bvh_route_probe.py`）：

1. `bpy.ops.import_anim.bvh(filepath=..., global_scale=1.0)`；
2. Blender 内置 numpy `np.load(model.npz)` → `v_shaped = v_template + shapedirs·betas`、`faces`、`weights`；
   网格坐标按坑 #2 转换；
3. 52 个 vertex group（按 **关节名** 而非骨骼列表顺序）+ Armature modifier + `parent`；
4. `scene.render.fps = 30`；`scene.frame_start/end` 取 action range；
5. `bpy.ops.export_scene.gltf(..., export_format="GLB", export_animations=True,
   export_anim_slide_to_zero=True)`。

实测结果（900 帧、6890 顶点）：**1.54 s / 1,159,428 B / 误差 6.7×10⁻⁵ m / validator 0 error + 1 warning**
（warning 同样是 `NODE_SKINNED_MESH_NON_ROOT`：Blender 把蒙皮网格挂在 armature 对象节点下；不影响播放，
把 mesh 节点提升到 scene 根即可消除）；BVH 文本中间产物 1.44 MB。
**结论**：改造工作量确实不高（BVH 写出器已在），但为了 GLB 这一个格式引入 Blender 依赖不划算；
如果 v1 想"顺手"多给用户一个 `.bvh`（Unity/UE/MotionBuilder 都吃），可以把 BVH 作为**附加产物**保留，GLB 仍走 (a)。

### 4.5 与 FlowHMR-Windows（衍生实现）的对照

本地 clone：`/home/beargod/projects/FlowHMR-Windows`（`4e52a18`，417 MB，含子模块）。

| 事实 | 出处 | 对 v1 的意义 |
|---|---|---|
| 它**没有**服务端"SMPL-H 网格+蒙皮 GLB"导出 | `flowhmr/core/export/` 只有 FBX/VMD/VRMA；GLB 仅在浏览器端给"重定向后的角色"生成（`retarget-export.js:123`） | 我们不能照抄，需自研；但可参考其写法 |
| 它有**纯 Python 手写 GLB** 的先例（VRM Animation，只有骨架无网格） | `flowhmr/core/export/vrma.py:191-267`（手写 accessor/bufferView/GLB 头、四元数符号连续、float32 断言、原子写） | 证明"手写 GLB"是该生态内的既有做法；可直接借鉴代码结构 |
| 其 `smplh2fbx.py` 被扩展：混音器风格骨名 `FBX_JOINT_NAMES`、T/A-pose 参考帧、稀疏关键帧、带校验的稠密加载器 `smplh_data.py` | 本地 diff（`flowhmr/core/export/smplh2fbx.py` vs 上游） | 关节名/校验逻辑可参考；**但这是衍生实现，不能当上游行为** |
| 其 `fbx_utils.py` 把插值从上游的 `eInterpolationConstant` 改成 `eInterpolationLinear`，并修了原子导出 | 本地 diff | 说明"逐帧关键帧 + 线性插值"是实践结论（glTF 也用 LINEAR） |
| `smplh_data.py` 校验：`J_regressor (52,6890)`、`weights (6890,52)`、`f (13776,3)`、`kintree_table (2,52)` 且 `row1 == arange(52)`、`shapedirs` 末维 10 或 16 | 本地 `flowhmr/core/bodymodels/smplh_data.py` | 可直接照抄这些断言作为导出前置校验 |
| 关节命名两套：上游 FBX 用 `Pelvis/L_Hip/...`；衍生版用 Mixamo 风格 `Hips/LeftUpLeg/...` | 两处代码 | v1 用 SMPL-H 语义名即可（`L_Hip` 等）；重定向是后续独立需求 |
| 其 `smplh2fbx.py` 用 `load_smplh_data`（`allow_pickle=False` 直接读 npz） | 同上 | 说明其分发的 model.npz 是稠密数组；**官方 MANO 版本可能含稀疏 pickle，读取要 `allow_pickle=True` 并兜底 `todense()`** |

---

## 5. SMPL-H 细节与坑

### 5.1 52 关节与 kintree

SMPL-H = SMPL 22 身体关节 + 30 手关节（5 指 × 3 节 × 2 手）。父表（`FlowHMR/flowhmr/core/export/fbx_utils.py:27`
与 `flowhmr/core/motion/motion_rep.py:14-20` 两处一致，本调研原型的 52 关节验证也用它）：

```
0 Pelvis(-1) 1 L_Hip(0) 2 R_Hip(0) 3 Spine1(0) 4 L_Knee(1) 5 R_Knee(2) 6 Spine2(3)
7 L_Ankle(4) 8 R_Ankle(5) 9 Spine3(6) 10 L_Foot(7) 11 R_Foot(8) 12 Neck(9)
13 L_Collar(9) 14 R_Collar(9) 15 Head(12) 16 L_Shoulder(13) 17 R_Shoulder(14)
18 L_Elbow(16) 19 R_Elbow(17) 20 L_Wrist(18) 21 R_Wrist(19)
左手 22..36 ← 20；右手 37..51 ← 21；每指 3 节链式：Index 22/23/24、Middle 25/26/27、
Pinky 28/29/30、Ring 31/32/33、Thumb 34/35/36（右手 +15）
```

- **不要硬编码**：直接读 `model["kintree_table"]` 并 `parents[0] = -1`。
- 节点名用同一张表（仅影响可读性；Blender 里重名会被加 `.001` 后缀，不影响蒙皮）。

### 5.2 权重与 4 影响上限

- 权重形状 `(6890,52)`，行和 1（衍生版校验 `allclose(sum, 1, atol=1e-4)`）。
- **每顶点影响数上限需实测**：SMPL 系列模型的 LBS 权重是稀疏的（社区实现普遍按 ≤4 处理，上游 FBX 导出不加限制），
  但本 checkout 没有模型文件，无法直接断言。**拿到真实 model.npz 后第一件事**：
  `(w > 0).sum(1).max()` 打印确认；若 >4，按 top-4 裁剪 + 归一化，并把丢弃质量打进日志（应 <1e-3）。
- 手部权重来自 SMPL-H 的手部扩展，手指影响 3 个关节、极少跨手，无需额外处理。

### 5.3 体型 / betas / shapedirs

- `betas (1,16)`，`shapedirs (6890,3,N)`，N 为 10 或 16（衍生版校验允许两者）；用 `nb = min(16, N)` 截断。
- npz 里 betas 是**整段常量**（`save_fbx` 取 `output["shapes"][0,:1]`），所以 GLB 只有一个固定体型，不做体型动画。
- 中性模型 `gender="neutral"`；GLB 不需要性别信息。

### 5.4 手指

- 52 关节里 30 个是手指关节，逐帧旋转来自 `poses[:,22:]`，照常写 rotation 通道即可。
- 若某帧手指旋转为 0，手指仍是直的；SMPL-H 的 rest 手型是自然张开。

### 5.5 T-pose / bind pose

- bind pose = 零 pose 的 SMPL-H（T-pose，手臂水平）+ betas 体型。SMPL-H 官方 rest 手臂基本水平
  （衍生实现 `vrma.py:106` 也把"水平手臂/手指"当作 rest）。
- glTF 不需要单独的 bind pose 数据：`inverseBindMatrices` 编码了它。
- 下游（Blender/Unity）里 GLB 的"rest pose"就是 T-pose；播放第 0 帧才是动画首帧。

### 5.6 180°Y 与 glTF 朝向

- npz 已经过 `_rotate_smplh_params_y180`（§2.1）→ GLB **不要再旋转**；角色正面 ≈ +Z（证据 §2.5）。
- 如果验收时发现角色背对相机，说明某处多加了 180° 或少了；用 `web_demo.png` 同款片段对照。
- 若将来需要"面向 -Z"（某些引擎/VRM 1.0 约定），加一个根节点 `rotation = (0,1,0,0)`（180° about Y）即可，**不要**改数据。

### 5.7 posedirs（姿势混合形状）

- `posedirs (6890,3,459)` 在 `SMPLMesh.forward` 里被 **显式禁用**（`smpl_skeleton.py:429/442`
  `use_pose_blending=False`），FBX 导出也不用。→ GLB 纯 LBS 与网页 viewer、FBX 完全一致。
- 若未来要开：glTF 只能用 `morph targets` + 动画 `weights` 通道表达（459 个 target，体积爆炸），
  或烘焙成每帧顶点（回到 6 MB 级）。**v1 明确不做**。

### 5.8 脚在地面 / root motion / inplace

- `trans` 是训练数据世界坐标下的骨盆位移；`export_mesh_sequence` 注释明确"不做 ground alignment：Y=0 是地面，
  模型根高度原样显示"（`server.py:529`）。→ GLB 也保持原样；是否贴地取决于 FlowHMR 输出质量
  （上游可选后处理里有 contact/IK，`--postprocess`）。
- v1 不自动贴地（自动平移会破坏"与网页 viewer 一致"）；若产品要贴地，加一个可选步骤：
  取全部帧全部脚趾/脚踝顶点的最小 Y，整体平移根节点通道（注意会改变 Y=0 语义）。
- `--inplace`：冻结 XZ（§3.5）。

### 5.9 精度与体积估算（实测 + 公式）

单帧/单关节旋转 = 16 B；每帧根平移 = 12 B；几何（6890/13776）：

| 部分 | 字节 | 备注 |
|---|---|---|
| POSITION float32×6890 | 82,680 | 15% |
| NORMAL float32×6890 | 82,680 | 15% |
| JOINTS_0 ubyte×4×6890 | 27,560 | 5% |
| WEIGHTS_0 float32×4×6890 | 110,240 | 20%（可换 unorm16 省 55 KB） |
| indices uint16×3×13776 | 82,656 | 15% |
| inverseBindMatrices 52×64 | 3,328 | 0.6% |
| 动画旋转 52×16×F | F×832 | 900 帧 = 748,800（64%） |
| 动画根平移 12×F | F×12 | 900 帧 = 10,800 |
| times 4×F | F×4 | 900 帧 = 3,600 |
| JSON | ~19,300 | 与 F 无关 |

- **实测**：155 帧 539,888 B；900 帧 1,171,716 B。线性外推：10 分钟（18,000 帧）≈ 15.7 MB。
- 精度：float32 顶点在 1 m 尺度上误差 ~1e-7 m；实测 Blender 往返 6.96e-7–9.79e-7 m。
  如需更小：旋转用 normalized 16-bit（规范允许 `snorm16` 输出 rotation）、JOINTS/WEIGHTS 用 ubyte/unorm8、
  动画按误差阈值稀疏化（例如每 2 帧保留 1 帧，误差 <1 mm）→ 可到 0.4 MB/30 s 量级。

### 5.10 许可与分发（重要）

- 上游文档：SMPL-H 来自 AMASS `smplh_amass_neutral` 发布版，需 MANO/SMPL 注册与许可
  （`FlowHMR/docs/resources.md:42-46`）。MANO 许可是**非商业研究**用途。
- 本机上次尝试用了公开镜像 `Tevior/smplh` 的 `neutral/model.npz`（84 MB）绕过 MANO 注册
  （`prewipe-backup/LOCAL_SETUP.md` §2）——**合规风险，v1 上线前必须理清**。
- FlowHMR 权重本身也是非商业许可（`FlowHMR Model Weights License`，见 `LOCAL_SETUP.md`）。
- **GLB 内嵌了两类"模型数据"**：`WEIGHTS_0`（SMPL-H 的 skinning weights）与由 `v_template+shapedirs` 生成的网格。
  对外分发 GLB 前需确认这属于"输出作品"还是"模型再分发"；保守做法：GLB 只对运行者本人提供（自托管/本地部署），
  不在仓库/公开 CDN 分发示例 GLB。
- `smpl_neutral_J_regressor.pt`（647 KB，GVHMR 公开资产，`FlowHMR/docs/resources.md` 同段）**GLB 导出不需要**，
  但 v2m 推理需要它（`pipeline_v2m.py:56`）。

---

## 6. 验收方法（v1 应固化为脚本）

### 6.1 格式校验：Khronos glTF-Validator

```bash
(cd .scratch/video-to-glb-v1/research/probe && npm install --no-save gltf-validator)   # ~1 MB
node .scratch/video-to-glb-v1/research/probe/validate.cjs motion.glb
# 或把 node_modules 放在别处：GLTF_VALIDATOR_PATH=/path/to/dir node .../validate.cjs motion.glb
```

预期：`0 0 0 0`。任何 error（尤其是 `ACCESSOR_INDEX_*`、`MESH_PRIMITIVE_ATTRIBUTES_ACCESSOR_*`、
`INVERSE_BIND_MATRICES_*`、`ANIMATION_SAMPLER_*`）都必须修掉。
参考实现实测：demo/900 帧两个文件均为 **0/0/0/0**（本机 npm `gltf-validator` 2.0.0-dev.3.10）。

### 6.2 结构校验：Blender 5.3 无头导入（本机已装）

```bash
blender -b --factory-startup -P tools/glb/validate_glb_blender.py -- motion.glb
```

预期打印（参考实现实测）：

```
meshes: [('SMPL_H_body', 6890)]      # 顶点数 = 6890（若 20670 说明法线/UV 把顶点拆开了）
armatures: [('SMPL_H', 52)]          # 52 根骨
vertex groups: 52  armature modifier: True
actions: ['motion']                  # 52×4 + 3 = 211 条 fcurve
```

### 6.3 几何正确性：逐帧 vs numpy LBS（本调研已实现）

Blender 里对若干帧 `frame_set(f)` → depsgraph 求值 → `to_mesh()` → 世界坐标 → 转回 glTF Y-up
（Blender 空间 = `(x, -z_gltf, y_gltf)`），与 numpy LBS（§3 公式）逐顶点比较。

实测：`frame 0/1/40/77/154` 最大误差 **6.96e-7–9.79e-7 m**（float32 极限）；若走 BVH 路线是 6.7e-5 m（BVH 文本精度）。
这个测试不需要真实模型也能在 CI 里跑（合成 body model + 合成动作），是防回归的主力。

### 6.4 目视验收（真实片段）

1. **three.js glTF viewer**：<https://gltf-viewer.donmccurdy.com/> 拖入 GLB → 应看到 52 骨骼、动画自动播放；
   或用 <https://gltf.report/> 检查层级/动画通道。
2. **Blender**：导入 GLB → `Object`/`Armature` 下 52 骨、`Object Data Properties > Vertex Groups` 52 组、
   `Action Editor` 里 `motion` action，拖动时间轴看到与网页 viewer 相同的动作。
3. **朝向**：角色正面朝 +Z（与 `FlowHMR/assets/web_demo.png` 同款视角）；**高度/贴地**与网页 viewer 一致
   （同一 npz 的 `export_mesh_sequence` 输出）。
4. **对比测试**：同一 mp4 跑一遍 web viewer 与 GLB，逐帧截图比对动作（应在视觉上一致）。

### 6.5 建议的 CI 断言

- GLB 魔数 `glTF`、version=2、JSON 可解析、`len(animations)==1`、`len(skins[0].joints)==52`、
  `meshes[0].primitives[0].attributes` 含 `POSITION/NORMAL/JOINTS_0/WEIGHTS_0`、`indices` 存在；
- `(T-1)/30` 与动画 input 的 `max` 相差 <1e-5；
- 顶点数 = 6890、三角面 = 13776；
- Blender 逐帧误差 < 1e-5 m（§6.3）；
- gltf-validator 0 error。

---

## 7. v1 实现量预估

### 7.1 代码量

| 文件 | 内容 | 行数（参考实现实测） |
|---|---|---|
| `tools/glb/smplh_glb.py` | body model 读取/校验、rest 几何、法线、top-4 权重、GltfBuilder（accessor/bufferView/GLB 打包）、build_glb | **366**（实测，含注释；有效 ~300） |
| `tools/glb/npz_to_glb.py` | CLI、参数、错误码、原子写 | ~80（估算，尚未写） |
| `tests/test_glb_export.py` | numpy LBS 参考 + 结构/尺寸断言（合成模型） | ~150（估算） |
| `tools/glb/validate_glb_blender.py` | Blender 无头逐帧校验 | ~60（实测：`probe/check_glb_blender.py` 54 行） |
| 合计 | | **~650 行**，其中新增逻辑 ~450 行（约 400 行已在 `probe/` 跑通） |

工期估算（1 名熟悉 Python 的工程师）：**1.5–2.5 天**（含拿到真实 model.npz 后的联调与真实片段验收）；
若同时交付 BVH（复用 `prewipe-backup/tools/npz_to_bvh.py`）再加 **0.5 天**。

### 7.2 风险表

| # | 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|---|
| R1 | **body model 缺失**（MANO 许可未接受 / 未放置） | 高（当前就是） | 阻断 | 明确错误码 + 前端引导；本地部署文档写清下载与放置路径；不要在 CI 依赖真实模型（用合成模型测） |
| R2 | **许可**：SMPL-H/FlowHMR 权重非商业 + GLB 内嵌 weights/网格 | 中 | 法务阻断 | 见 §5.10；先自用/内测，公开分发前评审 |
| R3 | 真实权重 >4 影响/顶点，裁剪引入肉眼可见误差 | 低 | 视觉 | 拿到模型先 `(w>0).sum(1).max()`；>4 时对比裁剪前后顶点误差并记录 |
| R4 | 朝向/坐标判断错（多/少 180°） | 低（3 条证据） | 视觉返工 | §6.4 目视；约定"GLB 与 npz 完全同空间、零额外旋转"并写进文档/测试 |
| R5 | 上游未来打开 posedirs | 低 | GLB 与 viewer 不一致 | 在测试/文档里锁定"上游 `use_pose_blending=False`"这一假设；上游变更时同步（或改走 morph target） |
| R6 | 长视频体积（10 分钟 ≈ 16 MB）与加载时间 | 中 | 体验 | 旋转 16-bit / 关键帧稀疏化 / 分片导出（v1.1） |
| R7 | 无贴图/无 UV（灰模） | 高（预期） | 观感 | v1 接受；未来加 `smplh/textures/male_smplh.obj` UV + 贴图 |
| R8 | 贴地不准（npz 未做 ground alignment） | 中 | 观感 | 与网页 viewer 保持一致为 v1 目标；可选后处理平移 |
| R9 | JSON NaN / 非有限值导致导出器崩溃或坏文件 | 低 | 阻断 | 入参 `np.isfinite` 校验 + `allow_nan=False` |
| R10 | 后端文件服务：大文件流式/断点 | 低 | 体验 | 1 MB 级无需特殊处理；`Content-Type: model/gltf-binary` |

### 7.3 建议的验收里程碑

1. **M1（0.5 天）**：`smplh_glb.py` + 合成模型单测通过（numpy LBS 误差 <1e-6、validator 0 错）。
2. **M2（0.5 天）**：接入真实 model.npz（拿到许可后），用 `flowhmr_demo.npz` 导出并在 Blender/three.js 目视通过。
3. **M3（0.5–1 天）**：接 Rust 后端/网页下载链路，跑通一条真实视频（含朝向/贴地/时长验收）。
4. **M4（0.5 天）**：CI 断言 + 文档 +（可选）BVH 附带产物。

---

## 8. 与上游/衍生实现的差异备忘（供后续维护）

- 上游 `FlowHMR/flowhmr/core/export/smplh2fbx.py` 的 `fbx_utils.DEFAULT_INTERP = eInterpolationConstant`
  （`fbx_utils.py:22`）：FBX 曲线逐帧常量插值。glTF 我们选 `LINEAR`（规范对 rotation 自动 slerp），30 fps 逐帧下差异可忽略。
- 上游 FBX 用 `scale = 100`（厘米）。**glTF 是米，不要乘 100**。
- 上游 FBX 每骨写欧拉角（`mat2euler`，`axes="sxyz"`）；glTF 写四元数，避免万向锁/插值差异。
- 上游 FBX 根平移 = `rest_pose_trans[0]*scale + trans`（`smplh2fbx.py:199`），与本文 `J_rest[0]+trans` 相同。
- 衍生实现 `FlowHMR-Windows` 的 VRMA 导出把 `local_joints_positions/smooth_root_pos` 用于重定向到 VRM 骨架，
  **GLB（源 SMPL-H 网格）不需要**这些辅助键；它们只服务于"换成别的角色"的需求。
- 衍生实现的 `smplh_data.py` 校验断言（形状/有限性/拓扑/权重行和）建议照抄进我们的 loader。

---

## 9. 参考实现位置

本调研写出的可运行原型（全部在仓库内，非 vendored 目录）：

| 文件 | 作用 | 验证结果 |
|---|---|---|
| `.scratch/video-to-glb-v1/research/probe/smplh_glb.py` | 纯 Python 导出器参考实现（366 行） | 本文 §4.1(a) 的全部数字由它产生 |
| `.../probe/probe_full.py` | 用仓库 demo npz + 合成体模跑导出、生成 LBS 参考 | 900 帧 1.12 MB / 0.17 s |
| `.../probe/check_glb_blender.py` | Blender 无头导入 + 逐帧 LBS 对比 | 误差 6.96e-7–9.79e-7 m |
| `.../probe/bench_blender.py` | Blender bpy 直接建骨架/蒙皮/动画并导出 GLB（方案 b 基准） | 900 帧 8.5 s；smooth 1.15 MB / flat 1.76 MB（`--smooth`） |
| `.../probe/probe_bvh_route_data.py` + `.../probe/bvh_route_probe.py` | 方案 f：npz→BVH→Blender→GLB 的端到端探针 | 900 帧 1.54 s / 1.16 MB / 6.7e-5 m / 0 error 1 warning |
| `.../probe/validate.cjs` | Khronos validator 包装（`node validate.cjs file.glb`） | 见 §6.1 |

生成物（临时，可重新生成）：`/tmp/glbexp/{demo.glb,long.glb,bvh_route.glb,reference.npz}`。

复现命令：

```bash
# 1) 纯 Python 导出（合成体模，因真实 model.npz 缺失）
python .scratch/video-to-glb-v1/research/probe/probe_full.py
(cd .scratch/video-to-glb-v1/research/probe && npm install --no-save gltf-validator)
node   .scratch/video-to-glb-v1/research/probe/validate.cjs /tmp/glbexp/long.glb
# 2) Blender 无头结构 + 逐帧校验
blender -b --factory-startup -P .scratch/video-to-glb-v1/research/probe/check_glb_blender.py
# 3) Blender 直接建骨架基准
blender -b --factory-startup -P .scratch/video-to-glb-v1/research/probe/bench_blender.py -- --frames 900
# 4) BVH 路线探针
python .scratch/video-to-glb-v1/research/probe/probe_bvh_route_data.py 900
blender -b --factory-startup -P .scratch/video-to-glb-v1/research/probe/bvh_route_probe.py
```

---

## 10. 来源与引用

**glTF / 标准**

- glTF 2.0 规范源码（本文引用的 skinning 公式、列主序、slerp、GLB 容器、accessor 对齐、POSITION min/max）：
  <https://github.com/KhronosGroup/glTF/blob/main/specification/2.0/Specification.adoc>
  - 蒙皮矩阵 `Σ W_i · M_{J_i} · B_{J_i}`，且“蒙皮网格不使用实例化节点的全局变换”：§Skins / Skinned Mesh Primitives
  - 四元数 `(x,y,z,w)`、矩阵列主序：§Data Alignment / Accessors
  - `LINEAR` + rotation = 球面线性插值、`dot<0` 取反：§Animations / Interpolation
  - GLB 头/块布局与 4 字节对齐：§GLB / Chunks
- 规范网页版：<https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html>
- Khronos glTF-Validator：<https://github.com/KhronosGroup/glTF-Validator>（npm `gltf-validator`）
- three.js `GLTFLoader` / `GLTFExporter` 文档：<https://threejs.org/docs/#examples/en/loaders/GLTFLoader>、
  <https://threejs.org/docs/#examples/en/exporters/GLTFExporter>
- glTF 在线 viewer：<https://gltf-viewer.donmccurdy.com/>；检查器：<https://gltf.report/>；
  gltf-transform（可选后处理/压缩）：<https://gltf-transform.dev/>
- Blender glTF I/O 手册：<https://docs.blender.org/manual/en/latest/addons/import_export/scene_gltf2.html>
- Blender BVH 导入手册（`axis_forward/axis_up/rotate_mode`）：<https://docs.blender.org/manual/en/latest/addons/import_export/anim_bvh.html>

**SMPL-H**

- SMPL-H / MANO 官方（许可与模型下载）：<https://mano.is.tue.mpg.de/>；SMPL：<https://smpl.is.tue.mpg.de/>
- smplx 官方实现（`to_np` 处理稀疏 J_regressor、`lbs`、`batch_rigid_transform`）：
  <https://github.com/vchoutas/smplx>
- AMASS（SMPL-H 动画数据，`smplh_amass_neutral`）：<https://amass.is.tue.mpg.de/>

**项目内代码（本地快照，行号为当前 checkout）**

- `FlowHMR/flowhmr/pipeline/v2m_inference.py:244`（`_rotate_smplh_params_y180`）、`:262`（`save_fbx`）、`:282-301`（npz 键）
- `FlowHMR/flowhmr/core/export/smplh2fbx.py:76`（`get_offsets_from_beta`）、`:142`（`convert_npz_to_fbx`）、`:151`（scale=100）
- `FlowHMR/flowhmr/core/export/fbx_utils.py:27`（52 关节名表）、`:241`（骨架构建）、`:277`（蒙皮）、`:321`（bind pose）
- `FlowHMR/flowhmr/core/bodymodels/smpl_skeleton.py:57`（关节名）、`:360`（`SMPLMesh`）、`:387`（forward）、`:429/442`（posedirs 关闭）
- `FlowHMR/flowhmr/core/bodymodels/lbs_function.py:73`（`batch_rigid_transform`）、`:140`（`lbs`）
- `FlowHMR/flowhmr/core/motion/motion_rep.py:14-20`（52 关节父表）、`:151-153`（`trans` 不是骨盆世界坐标）
- `FlowHMR/tools/web/server.py:526`（`export_mesh_sequence`：float16 顶点流、`up_axis=y`、无 ground alignment）
- `FlowHMR/tools/web/static/js/viewer.js:52-55`（相机 +Z 正对视角）
- `FlowHMR/docs/resources.md:42-46`（SMPL-H 来源与 `smpl_neutral_J_regressor.pt` 来源）、`:70`（motion npz 格式）
- `FlowHMR/data/rendering_data/scripts/smplh2fbx.py:192`（独立版 `compute_skeleton` 蓝本）、`:355`（scale 注释）
- 本仓库上次尝试（备份）：`/home/beargod/projects/mocap_studio.prewipe-backup/tools/npz_to_bvh.py`、
  `tools/bvh_to_fbx.py`、`LOCAL_SETUP.md`；上游 FlowHMR：<https://github.com/flowhmr/flowhmr>
- FlowHMR-Windows（衍生实现，本地 clone `/home/beargod/projects/FlowHMR-Windows` @ `4e52a18`）：
  `flowhmr/core/export/vrma.py:191-267`（纯 Python 手写 GLB 的先例）、
  `tools/web/static/js/retarget-export.js:123`（浏览器 GLTFExporter）、
  `flowhmr/core/bodymodels/smplh_data.py`（body model 校验断言）、
  <https://github.com/xiaoerofficial021-collab/FlowHMR-Windows>

**本调研产物**

- 原型与验证脚本：`.scratch/video-to-glb-v1/research/probe/`（见 §9）
- 生成的 GLB 与校验记录：`/tmp/glbexp/`（临时目录，可用 §9 命令重建：`demo.glb` / `long.glb` / `bvh_route.glb`）
