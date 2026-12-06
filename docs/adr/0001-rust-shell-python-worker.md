# 0001 Rust 外壳，Python 推理 worker

用户要求 React + Rust 的技术路线，同时推理内核完全绑在 PyTorch / CUDA / 上游 FlowHMR 模型栈上（`flowhmr/pipeline/v2m_inference.py` 内大量 torch/CUDA 调用，权重是 PyTorch checkpoint，还串着 YOLO26m、Pi4、SAM-3D-Body），用 Rust 重写推理不现实。因此决定：**Rust 承担外壳**——axum HTTP API、SQLite Run 状态、持久队列、worker 进程监督、前端静态资源服务；**Python 退为 worker 进程**，通过 stdio JSON-lines 协议与外壳通信，推理仍在进程内调用 `V2MInferenceEngine`。

v1 收敛：外壳只做 HTTP API（不做 CLI，不做 rust-embed 单二进制内嵌前端）；前端开发用 Vite proxy，生产由外壳服务 `web/dist`。

## Considered Options

- **全 Python（FastAPI + pydantic）**：接缝最少、最快兑现功能，但违背用户对 Rust 的明确偏好。
- **Rust CLI + Python Web**：两端走两条不同路径，「共用同一后端」名存实亡，已排除。
- **PyO3 在 Rust 里嵌入 Python**：省掉协议进程，但把 GIL、torch 初始化、崩溃隔离和版本耦合全绑在一起，失败模式更糟。
- **Rust 每任务 spawn 上游 CLI**：模型每次重载（数 GB、1–3 分钟），交互式工具不可接受。

## Consequences

- 每新增一个能力都要过一遍跨语言协议，因此协议必须在 `docs/spec/v1-contracts.md` 里先定型并版本化。
- 两套工具链、两套测试；`scripts/acceptance.sh` 必须同时覆盖 Rust、Python、前端。
- 外壳不持有 GPU，也不做任何数值计算：所有 SMPL-H / GLB 相关逻辑留在 Python，外壳只搬运 JSON 与文件路径。
- Worker 崩溃不会带崩服务；但外壳必须负责重启与 Run 失败收敛。
