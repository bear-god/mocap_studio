# 冻结 v1 接口契约：HTTP API、worker 协议、Run 目录与 SQLite schema

Type: task
Status: resolved
Blocked by: （无）

## Question

Rust 外壳、Python worker、React 前端三方并行开发前，需要一份各方都能照着实现的契约：HTTP 端点与错误语义、worker stdio JSON-lines 协议、Run 目录布局、SQLite 表结构、Stage 枚举与状态机、GLB 产物约定。

## Acceptance Criteria

- 新增 `docs/spec/v1-contracts.md`，包含：
  - **HTTP API**：`POST /api/runs`（multipart，字段 `video`，≤500MB）、`GET /api/runs`、`GET /api/runs/{id}`、`POST /api/runs/{id}/cancel`、`DELETE /api/runs/{id}`、`GET /api/runs/{id}/artifact/glb`（附件下载）、`GET /api/runs/{id}/artifact/npz`（可选）、`GET /api/runs/{id}/preview`（inline GLB，供 three.js）、`GET /api/health`；统一错误体 `{code, message}` 与状态码约定。
  - **Run 状态机**：`queued → running → succeeded | failed | cancelled`；取消语义；重启恢复（运行中 → failed，错误说明）。
  - **Stage 枚举**：`detection / camera / feature_extract / generation / glb_export`，进度 0–100 与 message。
  - **worker 协议**：每行一个 JSON；命令 `load / run / cancel / shutdown`；事件 `ready / stage / done / error / pong`；字段含 `protocol_version`、`run_id`；stdout 只放协议、日志走 stderr/文件。
  - **Run 目录布局**：`output/runs/<run_id>/`（`input.mp4`、`motion.npz`、`motion.glb`、`log.txt`、`meta.json`）。
  - **SQLite schema**：`runs(id, filename, status, stage, progress, error, created_at, started_at, finished_at, num_frames, fps, artifacts...)` + 迁移方式（sqlx migrations）。
  - **GLB 契约**：见 [`research/glb-export.md`](../research/glb-export.md) §1.3；下载文件名 `{video_stem}_flowhmr.glb`。
- 提供 `docs/spec/fixtures/` 下的 JSON 样例（stage 事件、done 事件、错误体、run 详情），供 Rust 与 Python 双方测试复用。
- 契约评审通过：与工单 06、08、09、10 的实现负责人无歧义（可自检：每个前端动作都能映射到端点；每个端点错误都能显示）。

## Notes

- 不要在契约里引入 v1 范围外的能力（参数面板、手动选人、重定向、长视频）。
- 固定参数：seed=0、cfg_scale=1.0、steps=20、max_frames=900、detector=yolo26m、person selection=auto。

## Answer

契约已冻结并产出可执行校验，`Status: resolved`。人工复核入口见契约 §11.3 与 §14；如要修改，按 §13 的流程同步契约 + fixtures 后重跑校验。

### 交付物

| 文件 | 内容 |
|---|---|
| [`docs/spec/v1-contracts.md`](../../../docs/spec/v1-contracts.md) | 15 节：HTTP API（9 个端点、`{code,message}` 错误体、状态码、前端中文文案映射、前端动作→端点自检）、Run 状态机（`queued → running → succeeded|failed|cancelled`、`cancel_requested`、崩溃/重启恢复）、5 个 Stage 与等权进度、worker JSON-lines v1（`load/run/cancel/shutdown/ping` + `ready/stage/done/error/pong`、stdout 纪律、监督时限）、Run 目录与 `meta.json`、SQLite 两表 + sqlx 迁移、GLB 硬约束与验收命令、NPZ 契约、变更管理 |
| [`docs/spec/fixtures/`](../../../docs/spec/fixtures/README.md) | 16 个样例：run detail（queued/running/succeeded/failed）、list、health（ready/degraded）、3 个错误体、`meta.json`、worker ready/stage/done/error、完整 session JSONL |
| [`docs/spec/fixtures/validate.py`](../../../docs/spec/fixtures/validate.py) | 仅标准库的 929 条断言：枚举、Run 不变量、进度公式、协议字段、跨文件一致性 |

### 关键决定（§14 逐条可评审）

- Run 目录输入名为 `input.<ext>`（mp4/mov 保留真实扩展名；`example.mp4` 即 `input.mp4`），避免 MOV 内容伪装成 MP4。
- 超长视频截断到 900 帧，不因时长拒绝上传。
- 取消不引入 `cancelling` 状态：`cancel_requested` 布尔 + `running`；30 s 未确认则强杀 worker 并置 `cancelled`。
- 重启时 `queued` / `running` 都置 `failed{server_restarted}`，不持久化队列、不自动续跑。
- Run 失败统一走 `done{failed}`；`error` 事件只表示命令没开始 / 进程不可用，避免双重终态。
- SQLite 用 `runs` + `run_stages` 两表；`error` 拆成 `error_code` / `error_message`，API 仍返回嵌套对象。
- Shell 写 `meta.json`；Worker 只写 `motion.npz` / `motion.glb` / `log.txt`。
- 服务端与 Worker 消息用英文，前端按稳定 `code` 映射简体中文文案。
- Worker 未就绪时上传返回 `503 worker_unavailable`，不排队孤儿 Run。
- GLB 导出错误码直接透传 `worker/glb` 的 `GlbExportError.code`，与已完成工单 06 对齐（`body_model_missing/body_model_invalid/unsupported_joint_count/motion_invalid/motion_missing/skin_weights_invalid/write_failed`）。
- 不支持 `Range` / 条件请求；`artifact/npz` 端点实现，但 v1 前端可不暴露。

### 与并行工单的对齐

- 工单 06 在本 session 期间 resolved；契约 §3.6 / §9.4 采用其 [`worker/glb/README.md`](../../../worker/glb/README.md) 的错误码表与 `worker/glb` 公共接口，Worker（08）无需二次包装。
- 工单 08 / 09 / 10 的验收项逐条映射到契约 §3.7、§6、§7、§8；没有新增端点、字段或 Stage 越出 v1 范围。
- 与上游行为对齐：Stage 名称取自 `FlowHMR/flowhmr/pipeline/v2m_inference.py` 的 `StageName`（`preprocess` / `sam_extract` 永不发射），取消回调语义取自 `cancel_check` / `step_callback`。

### 验证（可复现）

```bash
python3 docs/spec/fixtures/validate.py
# validating 16 fixtures in .../docs/spec/fixtures
# OK: 929 checks passed
```

负向自检（临时副本）：

- 把 `run-detail-running.json` 的 `progress` 改成 `71` → 退出码 1，报 `progress 71 != floor(sum/5) == 70`。
- 给错误体加 `detail` 字段 → 退出码 1，报 `error keys must be exactly code/message`。
- Markdown 相对链接检查：28 条链接，0 条坏链。

### 尚待

- 人工评审：契约 §14 的 13 条取舍是复核重点；若需变更，按 §13 同步契约、fixtures 与 `validate.py`。
- 本契约不依赖真实权重；GLB 的真实 `model.npz` 联调仍待工单 05（见工单 06 Answer）。
