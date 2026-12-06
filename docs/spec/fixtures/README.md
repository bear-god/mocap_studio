# v1 契约 fixtures

这些 JSON / JSONL 是 [`../v1-contracts.md`](../v1-contracts.md) 的机器可读样例，供 Rust 外壳（工单 09）、Python worker（工单 08）、React 前端（工单 10）的测试共用。它们是**契约示例**，不是某个 Run 的真实产物；字段必须与契约逐字一致。

## 文件

| 文件 | 对应契约 | 说明 |
|---|---|---|
| `run-create-response.json` | §3.4.1 | `POST /api/runs` 的 `201`（`queued`，5 个 Stage 全 `pending`） |
| `run-detail-running.json` | §3.3 / §3.4.3 | 运行中详情（总进度 70 = 350/5） |
| `run-detail-succeeded.json` | §3.3 / §4.2 | 成功终态（5 个 Stage 全完成） |
| `run-detail-failed.json` | §3.3 / §4.2 | 失败终态（`generation` 失败，错误码 `inference_failed`） |
| `run-list.json` | §3.4.2 | 列表响应，含 `running` / `succeeded` / `failed` |
| `run-meta.json` | §7.4 | Run 目录里的 `meta.json` |
| `error-*.json` | §3.2 / §3.5 | 统一错误体；恰好 `{code, message}` |
| `health-ready.json` / `health-degraded.json` | §3.4.9 | `ok` 与 `degraded` 两种健康态 |
| `worker-ready.json` | §6.5 | `ready` 事件 |
| `worker-stage.json` | §6.6 | `stage` 事件（`generation` @ 50） |
| `worker-done.json` | §6.7 | `done{succeeded}` 事件 |
| `worker-error.json` | §6.8 | `error` 事件（`engine_load_failed`） |
| `worker-session.jsonl` | §6 | 一条完整会话：`load → ready → run → 5 stages → done → ping → pong → shutdown` |

`worker-session.jsonl` 可以直接当作 fake worker 的脚本（工单 09）或协议解析测试的输入（工单 08）；它里面的 `stage` / `done` 事件与上面的独立 fixture 一致。

## 交叉一致性

- `run-detail-succeeded.json`、`worker-done.json`、`run-meta.json` 的产物尺寸与 sha256 必须相同。
- `worker-stage.json` 必须逐字出现在 `worker-session.jsonl` 中。
- `run-list.json` 中每个 RunSummary 必须与对应详情 fixture 的同名字段一致。

这些交叉约束由 `validate.py` 断言。

## 校验

```bash
python3 docs/spec/fixtures/validate.py
```

仅依赖 Python 标准库。输出每个文件的检查结果与最终 `OK`；发现不一致时以非 0 退出。

## 修改规则

改契约 → 同时改 fixtures → 跑 `validate.py` → 在相关工单 Answer 里注明。不要只改一边。
