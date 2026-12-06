# 研究：环境与资源清点

Type: research
Status: resolved
Blocked by: （无）

## Question

要在本机（Arch / RTX 4090）跑通 FlowHMR 默认 V2M 推理链路，缺哪些代码、权重与系统依赖？各自从哪里获取、多大、如何校验？有哪些许可与人工步骤？Python 3.10 还是 3.11？运行时放哪里？

## Answer

结论详见 [`research/env-provisioning.md`](../research/env-provisioning.md)（528 行，含权重 sha256 表、渠道测速矩阵、命令清单、冒烟里程碑与风险登记）。

- **V2M 只需 1 个子模块**：`third_party/sam-3d-body`（pinned `b5c765a0…`）+ `tools/setup_pi4_camera.py` 生成的相机代码；YOLOX / VGGT / PHC 不需要。
- **子模块代码零下载**：本地 `FlowHMR-Windows/third_party` 的四个子模块 HEAD 与上游 `269e76ca` pinned SHA 逐一相同且工作区干净，可 rsync 复用。
- **Python 依赖零下载**：`~/.cache/uv` 保留上次验证环境的 cp311 轮子（torch 2.5.1+cu118 等），`~/.local/share/uv/python` 有 3.11.18 → **选 Python 3.11**（本机已验证 151 帧/27 s 端到端）；3.10 需重下约 2.4 GB 且未验证。
- **权重 6.77 GB**：ModelScope 覆盖 SAM3D 2.81 GB + FlowHMR 1.84 GB + YOLO26m 44 MB（11–14 MB/s，sha256 与官方逐字节一致）；**Pi4（1.86 GB，CC-BY-NC-4.0）与 SMPL-H（87 MB，sha256 `a60a7e29…`）目前只有 HF 渠道且线路很慢** —— 由工单 04 解决。
- **可先跑通**：`--static_camera` 或 `--camera simplevo` 可绕开 Pi4；SMPL-H 是任何推理的硬依赖。
- **运行时要满足上游包根相对路径**：`ckpts/`、`checkpoints/`、`assets/body_models/`、`third_party/` 都必须位于运行时目录内。
- **许可**：FlowHMR 权重 / SMPL-H / Pi4 非商业；YOLO26 为 AGPL-3.0。
