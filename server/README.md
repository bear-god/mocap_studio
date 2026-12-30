# Rust 外壳（server）

承载 v1 契约中的 HTTP API、SQLite Run 状态、串行队列、Python Worker 进程监督与前端静态资源服务。实现依据是 [`docs/spec/v1-contracts.md`](../docs/spec/v1-contracts.md)；外壳不包含推理或 GLB 生成逻辑。

## 构建与运行

```bash
cd server
cargo build
cargo run
```

默认监听 `127.0.0.1:8787`，健康检查：`curl http://127.0.0.1:8787/api/health`。

运行前需准备 `MOCAP_ENGINE_ROOT` 与 `MOCAP_WORKER_PYTHON`（见 [`docs/setup.md`](../docs/setup.md)）。缺失时外壳仍会启动，`worker.state = "unavailable"`、`worker.last_error.code = "worker_config_missing"`，上传返回 `503 worker_unavailable`。

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `MOCAP_ENGINE_ROOT` | 无（必需） | `engine/flowhmr` 路径；传给 Worker |
| `MOCAP_WORKER_PYTHON` | 无（必需） | venv 内 Python 路径；宿主为 `engine/.venv/bin/python` |
| `MOCAP_OUTPUT_DIR` | `<repo>/output` | Run 目录、DB 与 `shell.log` 根 |
| `MOCAP_DB_PATH` | `<MOCAP_OUTPUT_DIR>/mocap.db` | SQLite 文件 |
| `MOCAP_BIND` | `127.0.0.1:8787` | HTTP 监听地址 |
| `MOCAP_WEB_DIST` | `<repo>/web/dist` | 前端构建产物；缺失时仅不挂载静态站点，API 照常工作 |
| `RUST_LOG` | `info` | tracing 级别过滤；日志同时写入 stderr 与 `<MOCAP_OUTPUT_DIR>/shell.log` |

仓库根默认从可执行文件位置、当前目录或编译期 `CARGO_MANIFEST_DIR` 推断（寻找 `server/Cargo.toml`）。Worker 固定以 `cwd = 仓库根目录`、`argv = [$MOCAP_WORKER_PYTHON, "-m", "worker.main"]` 启动，环境继承并附加 `MOCAP_ENGINE_ROOT` 与 `MOCAP_OUTPUT_DIR`。

## 目录与模块

| 路径 | 职责 |
|---|---|
| `src/main.rs` | 二进制入口，加载配置、等待信号并优雅关闭 |
| `src/config.rs` | 环境变量解析、固定超时/上限常量 |
| `src/api.rs` | axum 路由、multipart 流式上传、产物下载/预览、静态站点与 CORS/超时/大小限制 |
| `src/orchestrator.rs` | 单 Run 协调器：串行队列、Run 状态机、Worker 握手/心跳/超时/退避与恢复 |
| `src/worker.rs` | 子进程拉起、stdio JSON-lines 行读取（1 MiB 上限）、信号与退出信息 |
| `src/protocol.rs` | v1 协议命令/事件编解码与 `protocol_version` 校验 |
| `src/db.rs` | sqlx SQLite 连接、PRAGMA、迁移、状态迁移事务与查询投影 |
| `src/meta.rs` | `meta.json` 快照生成与 `.tmp` + fsync + rename 原子写入 |
| `src/logging.rs` | tracing 订阅器，同时写 stderr 与 `shell.log` |
| `src/state.rs` | 进程内健康/队列运行时状态与 `AppState` |
| `migrations/0001_init.sql` | 契约 §8.3 + §8.4 的初始 schema |

## 实现要点

- 上传在读取请求体之前先检查 Worker 状态；流式写入 `input.<ext>.part`，同时计算 sha256，完成后 fsync 再原子 rename 为 `input.<ext>`，失败会删除半成品目录。
- 写事务使用 `BEGIN IMMEDIATE`，读详情/列表使用读快照事务；连接建立时启用 WAL、外键、`busy_timeout=5000` 与 `synchronous=NORMAL`。
- 派发到 Worker 前不持有数据库事务；`done` 成功时校验 `motion.glb` / `motion.npz` 的文件存在性、大小与 sha256，与状态/元数据不一致则按 `artifact_missing` 失败并重启 Worker。
- 监督时序（默认值）：就绪 300 s、空闲 ping 15 s / pong 10 s、派发首 Stage 120 s、取消确认 30 s、关闭 10 s → SIGTERM → 2 s → SIGKILL、崩溃退避 1/2/4/8/16/30 s，之后每 60 s 重试。非致命 `engine_load_failed` 保留同一 Worker 进程并按退避重试 `load`。测试通过 `Config::timeouts` 缩短这些时间。
- 启动时先执行 §8.7 恢复扫描（`queued` / `running` → `failed{server_restarted}`）并重写对应 `meta.json`，再拉起 Worker。
- 坏 JSON/未知事件类型的 Worker stdout 行会记录到 `shell.log` 并忽略；超过 1 MiB 的行或阶段乱序视为协议错误；重复或迟到的 Stage 事件按取 max、保留最新 message 合并，已终态 Run 的 Stage 事件忽略并记日志。

## 依赖与 crates 镜像

单 crate 依赖：`axum`（multipart）、`tokio`、`serde` / `serde_json`、`sqlx`（SQLite + 迁移）、`tracing` / `tracing-subscriber`、`tower-http`（CORS、请求体限制、超时、静态文件）、`tokio-util`（流式响应）、`sha2`、`uuid`、`chrono`、`libc`。`Cargo.lock` 随仓库提交。

默认使用 crates.io；若线路较慢，可在 `~/.cargo/config.toml` 配置任意 crates.io 镜像源（本机使用 rsproxy sparse 索引）后执行 `cargo fetch`。仓库不包含硬编码镜像配置。

## 测试

```bash
cd server
cargo fmt --check
cargo clippy --all-targets -- -D warnings
cargo test
```

测试不依赖 GPU、真实权重或 Worker 实现：`tests/fixtures/fake_worker.py` 是按 v1 协议脚本化的 Python 桩（写占位 GLB/NPZ），各集成测试在临时 `MOCAP_OUTPUT_DIR` 与随机端口上启动真实服务进程内实例。覆盖协议编解码、SQLite 迁移与恢复、上传校验与大小限制、成功/失败/取消/崩溃/超时/协议错误、产物下载与预览响应头、健康状态、删除顺序及重启恢复；单元测试另覆盖 `worker-session.jsonl` 等契约 fixtures。
