# 搭建推理运行时（engine/）并冒烟

Type: task
Status: open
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
