# 实现 Python 推理 worker（stdio JSON-lines）

Type: task
Status: open
Blocked by: 05, 06, 07

## Question

实现常驻 Python worker：启动时加载一次 FlowHMR `V2MInferenceEngine`，接收 Rust 命令并执行 Run，逐阶段上报进度、支持取消、自动选人，写出 `motion.npz` 后调用 GLB 导出器生成 `motion.glb`，全程遵循工单 07 的契约。

## Acceptance Criteria

- 新增 `worker/` 包：`main.py`（stdio 循环与协议编解码）、`engine.py`（从 `MOCAP_ENGINE_ROOT` 导入并构建 `V2MInferenceEngine`，模型加载失败给出可诊断错误）、`runner.py`（调用 `process_video(..., progress_callback=..., cancel_check=..., person_selector=None)`；输出目录与参数固定）、`protocol.py`（与 07 契约对应的 dataclass/校验）、日志写到 `output/runs/<run_id>/log.txt`。
- 协议单测：用 fake engine（不加载 torch 模型）覆盖 load/run/cancel/shutdown、stage 单调进度、错误路径、未知命令、并发 run 拒绝；CI 可跑。
- 集成测试（标记 slow）：真实 engine 跑 `assets/example/example.mp4 --static_camera`（或可用后端），产出 npz（151 帧）与 GLB，事件流完整。
- 取消：Run 进行中收到 cancel 后在阶段回调处中止，进程保持可用；崩溃/退出码非 0 时 stderr 有 traceback。
- 文档：`worker/README.md` 说明启动命令、环境变量、协议版本与调试方法。

## Notes

- 复用上游 `tools/web/server.py` 的 `run_job` 骨架作为阶段/取消语义参考，但不依赖 Flask。
- 模型加载约 1–3 分钟、显存峰值约 9–12 GiB（见 env 研究 §9），worker 启动超时要与工单 09 的 supervisor 对齐。
