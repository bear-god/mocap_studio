# 实现 Rust 外壳：axum API、SQLite、任务队列与 worker 监督

Type: task
Status: open
Blocked by: 07

## Question

实现 Rust 后端：单用户 HTTP API、上传落盘、SQLite Run 状态机、串行任务队列（单 GPU）、Python worker 进程监督与协议通信、GLB/NPZ 文件服务、前端静态资源服务。

## Acceptance Criteria

- 新增 `server/`（Cargo 项目，单 crate 起步）：axum + tokio + serde + sqlx(SQLite, migrations) + tracing + tower-http（CORS、body limit 与超时要有）。
- 实现工单 07 的全部 HTTP 端点；上传流式落盘（不整段进内存），拒绝非视频扩展名与超限大小。
- Run 队列串行执行；worker 由 server 拉起并监督：启动/就绪超时、崩溃后标记当前 Run 失败并按退避重启（或至少明确恢复策略）、关闭时优雅退出。
- 协议编解码单测 + fake worker 集成测试（一个脚本化 Python 桩按 07 契约发事件、写占位 GLB），覆盖：成功、失败、取消、worker 崩溃、重启后历史 Run 状态正确。
- 前端构建产物目录可配置；开发模式 `cargo run` 在 `127.0.0.1:8787` 提供 API；`GET /api/health` 返回 worker 状态。
- `cargo fmt --check`、`cargo clippy -- -D warnings`、`cargo test` 通过。

## Notes

- 已有 `rustc/cargo 1.100`；依赖走 crates.io（如线路慢可配镜像，记录在 README）。
- 不要在此工单实现推理或 GLB 逻辑；只做外壳与编排。
