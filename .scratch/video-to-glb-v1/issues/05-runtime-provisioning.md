# 搭建推理运行时（engine/）并冒烟

Type: task
Status: resolved
Blocked by: 04

## Question

如何把上游运行时与权重准备到本机并证明它可跑：provision 脚本、目录布局、权重校验、依赖安装（Python 3.11 + uv 缓存）、端到端冒烟（`--static_camera` 或可用后端）？完成后别的工单才能依赖它。

## Acceptance Criteria

- 根 `.gitignore` 增加 `engine/`（以及必要的临时目录）；`FlowHMR/` 工作区保持干净（`git status FlowHMR` 为空）。
- 新增 `scripts/provision.py`（或等价脚本）+ `docs/setup.md`，可重复执行、幂等、失败可断点重试：
  - 从 `FlowHMR/` 复制一份上游源码到 `engine/flowhmr/`（保持包根相对路径）；
  - 从本地 `FlowHMR-Windows/third_party/sam-3d-body` 复制子模块内容到 `engine/flowhmr/third_party/sam-3d-body`（校验 HEAD/SHA）；运行 `tools/setup_pi4_camera.py` 生成 `third_party/pi4_camera/`；
  - 用 `uv` 创建 Python 3.11 venv（优先命中 `~/.cache/uv`，缺包走阿里云镜像），安装 `requirements.txt` + `tools/web/requirements.txt`（按 env 研究文档的 constraints 固定 torch cu118 / numpy<2）；
  - 下载并校验权重到 `engine/flowhmr/{ckpts,checkpoints,assets/body_models}`：SAM3D 三件、flowhmr_latest ckpt+cfg、YOLO26m、SMPL-H（来自工单 04）、J regressor；每个文件打印并校验 sha256/大小。
- 冒烟通过并记录耗时/显存：M0 import torch+cuda → M1 权重齐全 → M2 SMPL-H 加载 → M3 SAM3D 加载 → M4 YOLO 检测 → M6 `run_v2m_demo_generation.py assets/example/example.mp4 --static_camera` 产出 `npz`（151 帧、30fps）。
- `docs/setup.md` 写明：一键命令、模型来源与许可、已知坑、预计磁盘（约 7–9 GB）与时间（约 20–30 分钟 + 下载）。

## Inputs from 研究工单 04

- **SMPL-H 已下载并校验**：`engine/.downloads/smplh/neutral/model.npz`（87,259,106 B，sha256 `a60a7e29d33f09ef1a6352907e2f485e161f471330ca40592764374063e751df`）。本工单只需复制到 `engine/flowhmr/assets/body_models/smplh/neutral/model.npz` 并复核 sha256。
- **Pi4 可选、后台下载**：唯一来源 HF `yyfz233/Pi4`，无国内镜像；研究文档给出了 64 路 × 512 KB Range 并行脚本（约 76 分钟，429 KB/s），期望 sha256 `fefacac1fb3d23d33c628c41f40d3ce3be98ca064c271948371805db7b5a0e69`。建议在后台任务里下载，不阻塞其它步骤；完成后校验再启用 `pi4`。
- **VGGT 可选、4 分钟**：ModelScope `facebook/VGGT-Omega`（4,576,706,117 B，sha256 `c02da418…`）可先下；若下载，额外跑一次 `--camera vggt --camera_interval 10` 冒烟并记录显存（预计约 17.2 GiB，接近 24 GB 上限，必要时降 `--sam_chunk_size`）。
- 完整渠道记录、许可说明与复现脚本：`research/resource-channels.md` §5、§6。

## Notes

- 依据 [`research/env-provisioning.md`](../research/env-provisioning.md) §2、§8、§9；权重表见 §3。
- 若只拿到 static 后端也不要阻塞冒烟：记录为已知缺口，默认相机策略按地图 Notes 执行（pi4 → vggt → simplevo → static）。
- 产出物路径：`scripts/`、`docs/setup.md`、`engine/`（gitignored）、根 `.gitignore`。

## Answer

运行时已在本机建成并冒烟通过。除 Pi4 权重（可选、仍在后台下载）外，全部验收项达成。

### 交付物

- `scripts/provision.py` —— 一键准备 `engine/`，六个步骤（`source` / `submodules` / `pi4-code` / `venv` / `weights` / `pi4-weight`），每步先查状态再动作，可反复执行；`--check` 只报告不写盘。
- `scripts/fetch_parallel.sh` —— HTTP Range 分块并行下载 + 断点续传 + sha256 校验，用于慢速境外资产（SMPL-H / Pi4）。
- `scripts/smoke.py` —— M0–M6 逐里程碑冒烟，每步独立子进程、后台采样显存峰值、输出耗时/显存表。
- `docs/setup.md` —— 布局、步骤、权重渠道与许可、冒烟记录、已知坑、FAQ。

### 实测（2026-12-06，本机 4090）

| 项 | 结果 |
|---|---|
| `provision.py` 全流程 | **4.5 分钟**，占盘 **11 GB**（venv 6.2 GB + 运行时 4.5 GB） |
| venv 安装 | **2.1 s**——`--offline` 全部命中 `~/.cache/uv`（cp311 轮子） |
| 权重下载 4.83 GB | **254.8 s**，ModelScope 直连 12–16 MB/s，逐文件 sha256 校验 |
| SMPL-H | 从 `engine/.downloads/smplh/` 复制，sha256 `a60a7e29…` 复核通过 |
| 子模块 | `sam-3d-body` HEAD `b5c765a0` 与上游 pinned 一致、工作区干净、105 个跟踪文件 |
| pi4_camera 代码 | 14 文件，`REVISION=32dfbea9` |
| `FlowHMR/` 快照 | 仍是 0 改动 |

### 冒烟（`scripts/smoke.py`）

| 里程碑 | 耗时 | 峰值显存 |
|---|---:|---:|
| M0 torch 2.5.1+cu118 / CUDA / 4090 | 1.5 s | 24 MiB |
| M1 `check_files()` 权重齐全 | 1.1 s | 21 MiB |
| M2 SMPL-H 52 关节 | 1.0 s | 21 MiB |
| M3 SAM3D 加载（bf16） | 15.1 s | 3,973 MiB |
| M4 YOLO26m 检测 | 3.5 s | 753 MiB |
| M5 Pi4 相机代码可导入 | 1.0 s | 21 MiB |
| **M6 端到端 `--static_camera`** | **34.0 s** | **10,125 MiB** |

M6：`=== Done | ok=1 failed=0 ===`，151 帧、2 条轨迹、自动选最长（151 帧）；模型加载 13.7 s + SAM 特征 15.8 s + 生成 18.8 s；产物 `engine/flowhmr/output/example/flowhmr_latest.npz`，`poses (151,52,3)` / `trans (151,3)` / float32，数值有限。
显存落在研究预估的 9–12 GiB 区间内，24 GB 有余量。

### 未完成 / 已知缺口

1. **Pi4 权重未就位**。HF 线路比研究时更差（64 路并行约 100–180 KB/s，非 429 KB/s），1.86 GB 预计 2–6 小时；下载已在后台跑，`.parts` 支持续传。因此 M7（默认 pi4 相机）未验，v1 暂以 `static` 为可用后端。
2. **VGGT 未准备**。ModelScope 上 4.58 GB 约 4 分钟可得，但需要额外 `third_party/vggt-omega` 代码与 `--camera_interval 10`（预计 17.2 GiB）。是否把它作为 v1 默认动态相机，留待地图「Not yet specified」决策。
3. **真实权重暴露了 GLB 导出器的缺陷**（工单 06 遗留）：真实 SMPL-H 单顶点最多 8 个非零影响，导出器按 top-4 裁剪且在丢失 > 1e-3 时拒绝导出；真实模型在顶点 1998 丢失 6.4e-3，导出报 `skin_weights_invalid`。运行时放宽阈值可导出（151 帧 536,568 B），Khronos validator **0 errors / 63 warnings**（`ACCESSOR_JOINTS_USED_ZERO_WEIGHT`），Blender 5.3 回读 **PASS**（52 骨骼 / 6890 顶点 / 52 顶点组 / `motion` 5.0 s）。已登记为工单 12。
