# 视频 → GLB 骨骼动画 v1

## Destination

在本机（Arch / RTX 4090）交付一个前后端分离、可实际使用的 v1：React 网页上传 mp4/mov（≤30 秒 / 900 帧）→ Rust 后端管理 Run → 常驻 Python worker 调 FlowHMR 推理（自动选人）→ 纯 Python 导出可下载、可在 Blender 打开的 GLB（SMPL-H 52 关节骨架 + 蒙皮网格 + 30fps 动画），网页内 three.js 可预览；以 `FlowHMR/assets/example/example.mp4` 端到端验收。

本 effort **包含实现**（用户明确要求，见工单「v1 范围与交付边界」），不是只交规格。

## Notes

- 与用户交互用简体中文；代码、接口、术语用英文。
- `FlowHMR/` 是 git submodule，固定在上游 `flowhmr/flowhmr` 的 `269e76ca`（只读基线，1 个 gitlink），不得直接修改；克隆后先 `git submodule update --init FlowHMR`，新代码全部写在它之外。
- 研究基础（本 session 已核实）：
  - [`research/glb-export.md`](research/glb-export.md)：GLB 导出路线；可运行原型与验证脚本在 `research/probe/`。
  - [`research/env-provisioning.md`](research/env-provisioning.md)：环境与资源清点、下载渠道、sha256、冒烟里程碑。
  - [`research/resource-channels.md`](research/resource-channels.md)：SMPL-H / Pi4 权重的渠道测试记录、许可与复现脚本。
  - [`research/camera-fallback-analysis.md`](research/camera-fallback-analysis.md)：相机降级方案（VGGT / SimpleVO / Static）分析。
- 参考资产：
  - 上次尝试的备份 `/home/beargod/projects/mocap_studio.prewipe-backup/`（ADR、GLOSSARY、LOCAL_SETUP 环境配方、BVH 工具）——经用户确认作为本轮基线。
  - 本地 `/home/beargod/projects/FlowHMR-Windows/`（子模块 HEAD 与上游 pinned SHA 一致；含公开下载源代码，仅作衍生参考）。
- 已定技术栈：Rust（axum + tokio + serde + sqlx/SQLite）、Python 3.11（uv venv，复用本机缓存）、React + Vite + TypeScript + Tailwind + TanStack Query + three.js、Playwright；Rust 与 Python worker 之间用 **stdio JSON-lines** 协议；GLB 由 worker 内纯 Python 生成。
- 运行时布局：`engine/`（gitignored；provision 出的上游运行时：源码副本 + 子模块 + `ckpts/` / `checkpoints/` / `assets/body_models/` 权重）、`output/`（Run 产物，gitignored）。`FlowHMR/` 只作只读参考，worker 通过 `MOCAP_ENGINE_ROOT` 指向 `engine/`。
- 相机后端：实现支持 `pi4` / `vggt` / `simplevo` / `static`；默认策略「Pi4 权重就绪 → pi4；否则 VGGT 权重就绪 → vggt（必须 `--camera_interval 10`）；否则 simplevo；否则 static」。SMPL-H 已下载并校验（`engine/.downloads/smplh/neutral/model.npz`），Pi4 可后台并行下载（约 76 分钟），VGGT 从 ModelScope 约 4 分钟可得。
- 许可：FlowHMR 权重、SMPL-H、Pi4 均为非商业许可；YOLO26 为 AGPL-3.0。v1 只本机自用，不对外分发；README 必须写明。
- 工作方式（详见 `docs/agents/issue-tracker.md` 的 Wayfinding 操作）：
  - 先认领（`Status: claimed`）再动工；完成后写 `## Answer`、改 `Status: resolved`，并把一行上下文指针追加到本文件 **Decisions so far**。
  - 一个 session 只解决一个工单；research 工单例外，可由子代理并行解决。
  - 实现类工单必须给出可复现的验证命令与结果；普通单测不得依赖 GPU、真实权重。
  - 涉及上游行为时以 `FlowHMR/` 子模块为准；`FlowHMR-Windows` 只作衍生参考。
- 关键路径：`05 → 12 → 08 → 11`。`04`、`06`、`07` 已就绪；`09`、`10` 只依赖 07，可并行开工。

## Decisions so far

- [v1 范围与交付边界](issues/01-v1-scope.md)：本机单用户；GLB = SMPL-H 52 关节骨架 + 蒙皮网格 + 30fps 动画；自动选人；前端含 three.js 预览；输入 ≤30 秒；验收 example.mp4；资源走公开镜像。栈：axum + SQLite + Python worker（stdio JSON-lines，无 CLI/内嵌前端）、Tailwind、Playwright、独立 `engine/` 运行时、纯 Python GLB、复用上次备份资产。
- [研究：GLB 导出实现路线](issues/02-glb-export-research.md)：纯 Python 手写 GLB 胜出（validator 0 错 0 警、Blender 回读 9.8e-7 m、900 帧 1.12 MB / 0.17 s）；Blender 只作验收工具。
- [研究：环境与资源清点](issues/03-env-provisioning-research.md)：Python 3.11 复用 uv 缓存；ModelScope 可覆盖 4.83 GB 权重；Pi4（1.86 GB）与 SMPL-H（87 MB）渠道仍缺；`--static_camera` / `simplevo` 可先跑通端到端。
- [研究：SMPL-H 与 Pi4 权重的可用获取渠道](issues/04-resource-channels.md)：SMPL-H 已经 HF 社区镜像并行分块下载并校验 sha256（`engine/.downloads/smplh/neutral/model.npz`，87,259,106 B）；Pi4 只有 HF 源、无国内镜像，64 路并行约 76 分钟可下（sha256 `fefacac1…`）；动态相机首选备选是 VGGT（ModelScope 4.58 GB、约 4 分钟、`--camera_interval 10` 约 17.2 GiB 显存）；三者的许可均仅限非商业、本机自用。
- [实现纯 Python npz → GLB 导出器及测试](issues/06-glb-exporter.md)：`worker/glb/`（仅 numpy）落地，接口 `export_npz_to_glb / build_glb / load_body_model` + 错误码；validator 0/0/0/0、Blender 逐帧误差 ≤5.8e-7 m、155 帧 539,884 B / 0.012 s、900 帧 1,171,720 B / 0.026 s、跨 numpy 1.26/2.5.5 逐字节一致；真实 `model.npz` 联调与目视验收依赖工单 05。
- [冻结 v1 接口契约](issues/07-contracts.md)：[`docs/spec/v1-contracts.md`](../../docs/spec/v1-contracts.md) 定义 9 个 HTTP 端点 + `{code,message}` 错误体 + 中文文案映射、`queued → running → succeeded|failed|cancelled` 状态机与 `cancel_requested`/重启恢复、5 个 Stage 与等权进度、worker JSON-lines v1（`load/run/cancel/shutdown/ping` + `ready/stage/done/error/pong`）、Run 目录与 `meta.json`、SQLite `runs`+`run_stages` 两表 + sqlx 迁移、GLB 硬约束（52 关节 / `motion` / `{video_stem}_flowhmr.glb`）；16 个 fixtures + `validate.py` 929 断言通过。取舍：`input.<ext>`、超长截断、未就绪 503、GLB 错误码透传工单 06。
- [搭建推理运行时（engine/）并冒烟](issues/05-runtime-provisioning.md)：`scripts/provision.py`（六步幂等 + `--check`）、`fetch_parallel.sh`（Range 分块并行）、`smoke.py`（M0–M6 带耗时/显存）落地；本机全流程 4.5 分钟 / 11 GB，venv 全命中 uv 缓存（2.1 s），4.83 GB 权重 254.8 s；M0–M6 全过，M6 端到端 34.0 s / 峰值 10,125 MiB、产物 `poses (151,52,3)`。Pi4 权重仍缺（HF 实测 100–180 KB/s，2–6 小时，后台续传中），v1 暂以 `static` 为可用后端。真实权重暴露导出器 top-4 裁剪缺陷，登记为工单 12。
- [修复 GLB 导出器对真实 SMPL-H 权重的兼容性](issues/12-glb-real-model-compat.md)：保留 top-4 + 重归一化（不启用 top-8），`DROPPED_WEIGHT_TOLERANCE` 调为 `1e-2`，零权重 padding 槽位关节号写 0；真实权重导出成功（151 帧 / 536,568 B / 丢弃 6.407e-3），validator 0 errors / 0 warnings，Blender 回读 PASS（逐帧误差 7.38e-7 m）；记录于 ADR 0003，测试 39 passed。

## Not yet specified

- 真实权重与真实视频到位后的画质验收（朝向、贴地、体型、根位移是否需要微调）——等运行时冒烟与端到端验收。
- Pi4 权重最终未下完时，v1 实际默认相机（vggt / simplevo / static）与画面质量差异——等运行时冒烟后确定验收所用后端。
- 4090 实测耗时/显存与上游 A100 数据的偏差（SAM chunk、attention 后端、VGGT interval）——等运行时冒烟记录。
- 后处理（RGBMocap 接触 / IK）与 `.bvh` 附加产物是否进入 v1.1。
- 打包与部署形态（单二进制、systemd、Docker、开机自启）。
- 下游工具链的具体重定向目标（Mixamo / UE / VRM）——v1 之后。

## Out of scope

- 多人手动选人 UI（v1 自动选最长/最大轨迹）。
- 参数面板（seed / steps / cfg / 相机 / 检测器 / 最大帧数）；v1 固定默认参数。
- 骨骼重定向（Mixamo / UE Mannequin / MetaHuman / VRM）与 FBX / VMD / VRMA / BVH 导出。
- 长视频（>900 帧）、实时/流式处理。
- 物理后处理（RGBMocap / Kimodo）开关。
- 训练、GRPO、PHC 仿真。
- 账号体系、多用户、公网部署、内网共享。
- CLI 与 rust-embed 单二进制（v1 只有 HTTP API + 前端）。
- 直接修改 `FlowHMR/`（submodule 内的上游代码）。
- 商业授权、对外分发或 SaaS。
- 移动端适配。
