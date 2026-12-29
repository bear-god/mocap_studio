# mocap_studio v1 接口契约

> 状态：**frozen**（`protocol_version = 1`）
> 适用工单：[06 GLB 导出器](../../.scratch/video-to-glb-v1/issues/06-glb-exporter.md)、[08 Python worker](../../.scratch/video-to-glb-v1/issues/08-python-worker.md)、[09 Rust 外壳](../../.scratch/video-to-glb-v1/issues/09-rust-shell.md)、[10 React 前端](../../.scratch/video-to-glb-v1/issues/10-react-frontend.md)、[11 端到端验收](../../.scratch/video-to-glb-v1/issues/11-acceptance.md)
> 上游依据：[`research/glb-export.md`](../../.scratch/video-to-glb-v1/research/glb-export.md) §1.3、§3.7、§3.9；[`map.md`](../../.scratch/video-to-glb-v1/map.md)
> 机器可读样例：[`fixtures/`](fixtures/README.md)；校验命令：`python3 docs/spec/fixtures/validate.py`

本文是 Rust 外壳、Python worker、React 前端三方唯一的接口事实来源。三者对同一行为的理解发生冲突时，以本文为准；修改本文必须同时更新 [`fixtures/`](fixtures/README.md) 并跑通校验脚本。本文不引入 v1 范围外的能力（见 [§12](#12-范围外能力v1-不实现)）。

---

## 目录

1. [约定与固定参数](#1-约定与固定参数)
2. [标识、时间与文件名](#2-标识时间与文件名)
3. [HTTP API](#3-http-api)
4. [Run 状态机](#4-run-状态机)
5. [Stage 模型](#5-stage-模型)
6. [Worker stdio JSON-lines 协议](#6-worker-stdio-json-lines-协议)
7. [Run 目录布局](#7-run-目录布局)
8. [SQLite schema 与迁移](#8-sqlite-schema-与迁移)
9. [GLB 契约](#9-glb-契约)
10. [NPZ 契约](#10-npz-契约)
11. [Fixtures 与契约自检](#11-fixtures-与契约自检)
12. [范围外能力（v1 不实现）](#12-范围外能力v1-不实现)
13. [变更管理](#13-变更管理)
14. [已定取舍（评审要点）](#14-已定取舍评审要点)

---

## 1. 约定与固定参数

### 1.1 规范用语

- **必须 / 不得**：契约要求，实现与测试按此断言。
- **应当**：默认实现，偏离时需在对应工单 Answer 中说明。
- **可以**：不约束。
- JSON 字段名一律 `snake_case`；时间、枚举、状态字符串区分大小写，不得改写。
- 所有 JSON 文本为 UTF-8，数值不得出现 `NaN` / `Infinity`（`json.dumps(..., allow_nan=False)`）。

### 1.2 固定参数

v1 没有参数面板（见 [§12](#12-范围外能力v1-不实现)）。Shell 在 `run` 命令中下发，Worker 必须原样校验：

| 参数 | 值 | 说明 |
|---|---|---|
| `seed` | `0` | 固定种子 |
| `cfg_scale` | `1.0` | float，JSON 中写作 `1.0` |
| `steps` | `20` | |
| `max_frames` | `900` | 超出则截断（不是拒绝，见 §4.5） |
| `detector` | `"yolo26m"` | 上游检测器 |
| `camera` | `"auto"` | 由 Worker 在 `load` 时按 §1.3 解析成具体后端 |
| `person_selection` | `"auto"` | 不提供 `person_selector`，取最长/最大轨迹 |

`runs.params_json`、`GET /api/runs/{id}` 的 `params`、Worker `run` 命令的 `params` 三处必须是同一组键值（键顺序不影响比较）。

### 1.3 相机后端解析（Worker 在 `load` 时执行一次）

1. Pi4 权重与代码就绪 → `pi4`
2. 否则 `simplevo` 可用（`pycolmap` 可导入）→ `simplevo`
3. 否则 → `static`

解析结果通过 `ready.engine.camera_backend` 上报，存入 `runs.camera_backend`，不参与 `run` 命令。就绪判定的确切条件由 Worker 在 `worker/README.md` 中写死。

### 1.4 共享环境变量

| 变量 | 默认值 | 使用方 | 说明 |
|---|---|---|---|
| `MOCAP_ENGINE_ROOT` | 无（必需） | Worker | `engine/flowhmr` 绝对路径，含 `ckpts/`、`checkpoints/`、`assets/body_models/` |
| `MOCAP_OUTPUT_DIR` | `<repo>/output` | Shell + Worker | Run 目录、DB、日志根 |
| `MOCAP_DB_PATH` | `<MOCAP_OUTPUT_DIR>/mocap.db` | Shell | SQLite 文件 |
| `MOCAP_BIND` | `127.0.0.1:8787` | Shell | HTTP 监听地址 |
| `MOCAP_WEB_DIST` | `<repo>/web/dist` | Shell | 前端构建产物，缺失时不挂载静态站点（API 仍可用） |
| `MOCAP_WORKER_PYTHON` | 无（必需） | Shell | venv 内 Python 绝对路径（provision 工单写进 `docs/setup.md`） |

Shell 拉起 Worker 的方式固定为：

```text
cwd  = 仓库根目录
argv = [$MOCAP_WORKER_PYTHON, "-m", "worker.main"]
env  = 继承 + MOCAP_ENGINE_ROOT + MOCAP_OUTPUT_DIR
```

`MOCAP_WORKER_PYTHON` 或 `MOCAP_ENGINE_ROOT` 缺失时，Shell 必须启动成功但 `worker.state = "unavailable"`、`worker.last_error.code = "worker_config_missing"`，`GET /api/health` 可读；上传返回 `503 worker_unavailable`。这样前端仍能显示可读的错误，而不是白屏。

---

## 2. 标识、时间与文件名

### 2.1 Run id

- 格式：小写 UUID v4（`xxxxxxxx-xxxx-4xxx-[89ab]xxx-xxxxxxxxxxxx`），36 字符。
- 与目录名、DB 主键、API 路径、协议 `run_id` 完全相同。
- 由 Shell 在接收上传时生成；Worker 不得改写。

### 2.2 时间戳

- 格式：RFC 3339 UTC，毫秒精度，固定 `Z` 后缀：`2026-12-05T15:36:52.120Z`。
- DB 存 TEXT；按字符串排序即时间序。
- API 原样返回，不做时区转换。前端负责转成本地时间展示。
- 事件里的 `timestamp` 是产生时刻；`started_at` / `finished_at` 是状态迁移时刻。

### 2.3 原始文件名与 `video_stem`

- `filename` 是上传时的原始文件名（仅保留 basename，去路径），用于展示；长度上限 255 字符。
- `video_stem` = 去掉最后一个扩展名的 `filename`，按以下规则清洗为 ASCII 安全串：

```text
stem = filename 去掉最后一个 "." 及其后内容
video_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")[:80] or "video"
```

- 下载文件名一律由 `video_stem` 派生：`{video_stem}_flowhmr.glb`、`{video_stem}_flowhmr.npz`。
  例：`example.mp4` → `example_flowhmr.glb`；`我的视频.mov` → `video_flowhmr.glb`。
- 因此 `Content-Disposition` 只需要 ASCII 形式，不需要 RFC 5987 编码。

### 2.4 输入扩展名

- 接受且只接受 `.mp4`、`.mov`（大小写不敏感）；落盘时统一小写。
- Run 目录中的输入文件名是 `input.<ext>`，例如 `input.mp4` / `input.mov`。
  **不用 `input.mp4` 强行改名**：改名会让文件内容与扩展名不符，而 Worker 的转码/探测依赖真实扩展名；`example.mp4` 这一主路径的目录布局与验收要求完全一致。

---

## 3. HTTP API

### 3.1 总览

| 方法 | 路径 | 成功码 | 用途 |
|---|---|---|---|
| `POST` | `/api/runs` | `201` | 上传视频、创建 Run |
| `GET` | `/api/runs` | `200` | Run 列表（Library） |
| `GET` | `/api/runs/{id}` | `200` | Run 详情（含 5 个 Stage） |
| `POST` | `/api/runs/{id}/cancel` | `202` / `200` | 请求取消 |
| `DELETE` | `/api/runs/{id}` | `204` | 删除 Run 与产物目录 |
| `GET` | `/api/runs/{id}/artifact/glb` | `200` | 附件下载 GLB |
| `GET` | `/api/runs/{id}/artifact/npz` | `200` | 附件下载 NPZ（中间产物） |
| `GET` | `/api/runs/{id}/preview` | `200` | inline GLB，供 three.js 预览 |
| `GET` | `/api/health` | `200` | 服务 / Worker 健康状态 |

通用规则：

- API 前缀固定 `/api`，无版本号前缀（本机单用户；破坏性变更只允许在 v1 内以新增字段方式出现，见 §13）。
- 所有 JSON 响应 `Content-Type: application/json; charset=utf-8`。
- 无鉴权、无 Cookie、无 CSRF；默认只监听 `127.0.0.1`。
- 生产形态下前端与 API 同源（Shell 服务 `web/dist`）；开发形态由 Vite 把 `/api` 代理到 `http://127.0.0.1:8787`，因此 v1 不依赖 CORS。若启用 CORS，只允许 `http://localhost:5173` 与 `http://127.0.0.1:5173`。

### 3.2 统一错误体

所有非 2xx 的 API 响应必须返回：

```json
{"code": "payload_too_large", "message": "Video exceeds the 500 MiB limit"}
```

- 恰好两个字段：`code`（稳定、机器可读、`snake_case`）、`message`（英文、单行、≤500 字符，供日志与排障）。
- `message` 不面向最终用户；前端按 `code` 映射简体中文文案（§3.6）。
- 空响应体、HTML 错误页、纯文本错误都视为违约（前端会显示“服务内部错误”兜底）。

### 3.3 数据结构

#### `RunSummary`（列表项）

```json
{
  "id": "3f2b1c9e-8a4d-4f6b-9c0e-1d2a3b4c5d6e",
  "filename": "example.mp4",
  "video_stem": "example",
  "status": "succeeded",
  "stage": "glb_export",
  "progress": 100,
  "cancel_requested": false,
  "error": null,
  "created_at": "2026-12-05T15:36:52.120Z",
  "started_at": "2026-12-05T15:36:53.004Z",
  "finished_at": "2026-12-05T15:37:38.235Z",
  "num_frames": 151,
  "fps": 30,
  "duration_ms": 45231,
  "camera_backend": "pi4",
  "artifacts": {
    "glb": {"available": true,  "size_bytes": 539888,  "sha256": "…64 hex…"},
    "npz": {"available": true,  "size_bytes": 1245600, "sha256": "…64 hex…"}
  }
}
```

规则：

- `status`：`queued | running | succeeded | failed | cancelled`（§4）。
- `stage`：当前/最后执行的 Stage；`queued` 时为 `null`；其余见 §5。
- `progress`：整型 0–100，Run 总进度（§5.3）。
- `error`：`null` 或 `{"code": "...", "message": "..."}`；`failed` 时非空，其余状态必须为 `null`。
- `num_frames` / `duration_ms` / `camera_backend` 未知时为 `null`。
- `fps` 恒为 `30`。
- `artifacts.{glb,npz}`：三字段固定；未就绪时 `{"available": false, "size_bytes": null, "sha256": null}`。
- 时间字段：未发生时为 `null`。

#### `RunDetail`

= `RunSummary` + 两个字段：

```json
{
  "params": {"seed": 0, "cfg_scale": 1.0, "steps": 20, "max_frames": 900,
             "detector": "yolo26m", "camera": "auto", "person_selection": "auto"},
  "stages": [ /* 恰好 5 个，顺序固定，见 §5.2 */ ]
}
```

`POST /api/runs`、`GET /api/runs/{id}`、`POST /api/runs/{id}/cancel` 均返回完整 `RunDetail`。

#### `Stage`

```json
{
  "name": "generation",
  "status": "running",
  "progress": 50,
  "message": "ODE sampling done, exporting",
  "started_at": "2026-12-05T15:37:02.311Z",
  "finished_at": null
}
```

`status`：`pending | running | completed | failed | cancelled`（§5.2）。

### 3.4 端点定义

#### 3.4.1 `POST /api/runs`

请求：`multipart/form-data`，恰好一个文件 part，名字必须是 `video`：

```http
POST /api/runs HTTP/1.1
Content-Type: multipart/form-data; boundary=----x

------x
Content-Disposition: form-data; name="video"; filename="example.mp4"
Content-Type: video/mp4

<bytes>
------x--
```

约束：

| 项 | 规则 | 违例 |
|---|---|---|
| 文件 part | 恰好一个，名为 `video`，必须带 `filename` | `400 missing_video` / `400 invalid_request` |
| 扩展名 | `mp4` / `mov`（忽略大小写） | `415 unsupported_media_type` |
| 文件大小 | `> 0` 且 `≤ 524288000` B（500 MiB） | `400 empty_video` / `413 payload_too_large` |
| 请求体上限 | 525336576 B（501 MiB，给 multipart 头留 1 MiB） | `413 payload_too_large` |

服务端行为：

1. 请求开始即检查 `worker.state`；`starting` / `unavailable` → `503 worker_unavailable`，不读取请求体（前端会中断上传）。
2. 流式落盘到 `<output>/runs/<id>/input.<ext>.part`，同时计算 sha256；不得整段读入内存。
3. 成功后 `fsync` + 原子 `rename` 为 `input.<ext>`；生成 DB 行（`status=queued`、5 条 Stage 行 `pending`）与 `meta.json`（§7.4）。
4. 返回 `201` + `RunDetail`，`Location: /api/runs/{id}`。
5. 任何一步失败都要删除半成品文件与目录、回滚 DB 行（如果已创建），再返回错误。

注意：上传完成到真正开始执行之间 Worker 可能崩溃；Run 仍留在 `queued`，由监督逻辑决定何时派发（§4.4）。只有请求开始时 Worker 不可用才拒绝上传。

#### 3.4.2 `GET /api/runs`

Query：

| 参数 | 默认 | 约束 |
|---|---|---|
| `limit` | `50` | 1–200，整数 |
| `offset` | `0` | ≥0 整数 |

非法参数 → `400 invalid_query`。

响应：

```json
{
  "runs": [ /* RunSummary，按 created_at DESC, id DESC */ ],
  "total": 12,
  "limit": 50,
  "offset": 0
}
```

`total` 是过滤前的总行数（v1 无过滤参数）。前端在存在 `queued`/`running` 时每 1 s 轮询一次。

#### 3.4.3 `GET /api/runs/{id}`

- `200` + `RunDetail`。
- `404 not_found`：id 不存在或已删除。
- id 不是合法 UUID 时同样 `404 not_found`（不暴露细节）。

#### 3.4.4 `POST /api/runs/{id}/cancel`

| 当前状态 | 行为 | 响应 |
|---|---|---|
| `queued` | 直接置 `cancelled`，`finished_at=now`，`cancel_requested=true`，不下发 `cancel` | `202` + `RunDetail` |
| `running` | 置 `cancel_requested=true`，保持 `running`；向 Worker 发 `cancel` | `202` + `RunDetail` |
| `cancelled` | 幂等，无副作用 | `200` + `RunDetail` |
| `succeeded` / `failed` | 拒绝 | `409 run_not_active` |
| 不存在 | — | `404 not_found` |

`running` 的取消是协作式的：Worker 在下一个阶段回调 / ODE step 回调处中止，发 `done{cancelled}` 后 Shell 才把状态改为 `cancelled`。因此 `202` 之后的一段时间里 `status` 仍是 `running` 而 `cancel_requested=true`，前端必须显示“取消中…”且禁用重复取消。

Shell 必须在发出 `cancel` 后 **30 s** 内收到该 Run 的 `done`；超时则强制结束 Worker（`SIGKILL`）、把 Run 置为 `cancelled`，并按 §6.9 重启 Worker。

#### 3.4.5 `DELETE /api/runs/{id}`

- 仅允许终态：`succeeded` / `failed` / `cancelled`。
- `204`，无响应体；同时删除 DB 行（级联删 Stage）与 `output/runs/<id>/` 整个目录。
- `queued` / `running` → `409 run_active`（前端提示先取消）。
- 不存在 → `404 not_found`。
- 顺序：先删目录，成功后再删 DB 行；目录删除失败 → `500 internal_error` 且保留 DB 行。

#### 3.4.6 `GET /api/runs/{id}/artifact/glb`

- 前置条件：Run 为 `succeeded` 且 `artifacts.glb.available=true`。
- `200`，响应头：

```http
Content-Type: model/gltf-binary
Content-Disposition: attachment; filename="example_flowhmr.glb"
Content-Length: 539888
Cache-Control: no-store
```

- 文件流式输出 `output/runs/<id>/motion.glb`。
- 错误：`404 not_found`（Run 不存在）；`409 artifact_not_ready`（未成功）；`500 artifact_missing`（状态成功但文件缺失或 sha256 不符——属于不一致，前端提示重新转换）。
- v1 不支持 `Range` 与条件请求；服务端可以返回完整 `200`（客户端不得依赖 206）。

#### 3.4.7 `GET /api/runs/{id}/artifact/npz`

- 与 3.4.6 相同，但：

```http
Content-Type: application/octet-stream
Content-Disposition: attachment; filename="example_flowhmr.npz"
```

- 这是中间产物，允许缺失：`404 artifact_not_available` 表示该 Run 没有 NPZ。v1 Worker 总是产出 NPZ，因此成功 Run 正常不会出现该 404；它只覆盖文件被人为删除/未落盘的情况。
- 其余错误码同 3.4.6。

#### 3.4.8 `GET /api/runs/{id}/preview`

- 与 3.4.6 相同的文件与前置条件，但：

```http
Content-Type: model/gltf-binary
Content-Disposition: inline
Cache-Control: no-store
```

- 前端 three.js `GLTFLoader.load('/api/runs/{id}/preview')` 直接使用；不得触发下载。
- 错误码同 3.4.6。

#### 3.4.9 `GET /api/health`

永远 `200`，用 `status` 表达健康度（前端在拿不到 health 时才显示“后端不可达”）：

```json
{
  "status": "ok",
  "version": "0.1.0",
  "uptime_s": 1234,
  "worker": {
    "state": "ready",
    "protocol_version": 1,
    "worker_version": "0.1.0",
    "camera_backend": "pi4",
    "detector": "yolo26m",
    "device": "cuda",
    "restarts": 0,
    "last_error": null
  },
  "queue": {"queued": 0, "running": null}
}
```

- `status`：`ok`（`worker.state == "ready"`）或 `degraded`（其余）。
- `worker.state`：`starting`（已 spawn，等待 `ready`，包含模型加载的 1–3 分钟）| `ready` | `unavailable`（未运行、崩溃重试中、配置缺失）。没有 `busy`：单 GPU 串行由 `queue` 表达。
- `worker` 下除 `state`、`detector`、`restarts` 外，未就绪时允许为 `null`（`protocol_version`、`worker_version`、`camera_backend`、`device`）。
- `worker.last_error`：`null` 或 `{"code": "...", "message": "..."}`；`worker_config_missing`、`engine_load_failed`、`worker_crashed`、`worker_protocol_error` 等。
- `queue.running`：正在执行的 run id 或 `null`；`queue.queued`：排队数。
- 前端在 `degraded` 时显示顶部横幅，并禁用上传按钮。

### 3.5 错误码总表（HTTP）

| `code` | HTTP | 触发条件 | 前端中文文案 |
|---|---|---|---|
| `invalid_request` | 400 | multipart 结构错误、缺 `filename`、body 不可解析 | 请求格式不正确，请重试 |
| `missing_video` | 400 | 没有名为 `video` 的文件 part | 未选择视频文件 |
| `empty_video` | 400 | 文件 0 字节 | 视频文件为空 |
| `invalid_query` | 400 | `limit` / `offset` 非法 | 查询参数不正确 |
| `unsupported_media_type` | 415 | 扩展名不是 mp4/mov | 只支持 MP4 / MOV 视频 |
| `payload_too_large` | 413 | 超过 500 MiB | 视频超过 500 MB 上限 |
| `not_found` | 404 | Run 不存在 | 任务不存在或已被删除 |
| `run_active` | 409 | 删除 `queued` / `running` | 任务正在处理中，请先取消再删除 |
| `run_not_active` | 409 | 取消 `succeeded` / `failed` | 任务已结束，无法取消 |
| `artifact_not_ready` | 409 | Run 未成功就取产物 | 产物尚未生成，请等待任务完成 |
| `artifact_not_available` | 404 | NPZ 不存在 | 该产物不可用 |
| `artifact_missing` | 500 | 状态成功但 GLB 缺失/损坏 | 产物文件缺失，请重新转换 |
| `worker_unavailable` | 503 | Worker 非 `ready` | 推理服务尚未就绪，请稍后重试 |
| `internal_error` | 500 | 未分类的服务端错误 | 服务内部错误，请查看日志 |

### 3.6 Run 失败码（`run.error.code`）

Worker 通过 `done.error.code` 上报，Shell 原样存入 `runs.error_code`；GLB 导出器抛出的 `GlbExportError.code` 直接透传（见 §9.4），不得改写：

| `code` | 含义 | 前端中文文案 |
|---|---|---|
| `server_restarted` | 服务重启导致中断（Shell 生成） | 服务重启导致任务中断，请重新上传 |
| `worker_crashed` | Worker 进程异常退出（Shell 生成） | 推理进程异常退出，请重试 |
| `worker_protocol_error` | 协议违约（活动 Run 未发 `done` 就退出、重复 `done`、阶段乱序等；Shell 生成） | 推理进程通信异常，请重试 |
| `worker_timeout` | Worker 启动/派发超时（Shell 生成） | 推理服务启动超时，请稍后重试 |
| `inference_failed` | 上游推理抛异常 | 转换失败 |
| `invalid_input` | 视频不可解码 / 无有效帧 | 视频无法读取，请换一个文件 |
| `body_model_missing` | 缺 SMPL-H `model.npz` | 缺少 SMPL-H 模型文件，请先完成环境准备 |
| `body_model_invalid` | 模型数组缺失/形状错/NaN/权重行非法 | SMPL-H 模型文件损坏，请重新准备环境 |
| `unsupported_joint_count` | 关节数不是 52 | 只支持 SMPL-H 52 关节动作 |
| `motion_invalid` | npz 缺键、形状不符或含 NaN | 动作数据不合法，请重试 |
| `motion_missing` | 找不到 npz（推理未产出或导出前丢失） | 动作数据缺失，请重试 |
| `skin_weights_invalid` | top-4 裁剪损失 > 1e-2 或存在零权重顶点 | 蒙皮权重异常，请检查模型文件 |
| `write_failed` | 产物目录不可写 / 原子写失败 | 产物写入失败，请检查磁盘空间 |
| `glb_export_failed` | 其他未分类的导出异常 | GLB 导出失败，请重试 |
| `internal_error` | Worker 内部未分类错误 | 服务内部错误，请查看日志 |

`run.error.message` 是英文技术信息（可能含异常类型），前端放在“详情/排障”折叠区，不作为主文案。

### 3.7 前端动作 → 端点映射（自检用）

| 前端动作（工单 10） | 端点 | 说明 |
|---|---|---|
| 进入页面、显示服务状态 | `GET /api/health` | `degraded` 时禁用上传并显示横幅 |
| 最近任务 / Library 列表 | `GET /api/runs?limit=50` | 有活动 Run 时 1 s 轮询 |
| 拖拽上传 + 上传进度 | `POST /api/runs` | 用 `XMLHttpRequest.upload.onprogress` |
| Run 详情 / 阶段进度 | `GET /api/runs/{id}` | 1 s 轮询，终态停止 |
| 取消 | `POST /api/runs/{id}/cancel` | `202` 后显示“取消中…” |
| 删除历史 | `DELETE /api/runs/{id}` | 仅终态；`409` 时提示先取消 |
| three.js 预览 | `GET /api/runs/{id}/preview` | `GLTFLoader` + `AnimationMixer` |
| 下载 GLB | `GET /api/runs/{id}/artifact/glb` | `<a download>` 或 `location.href` |
| （可选）下载 NPZ | `GET /api/runs/{id}/artifact/npz` | v1 UI 可以不暴露 |

每个端点的每一种错误码（§3.5、§3.6）都有对应中文文案；没有专属文案的未知 `code` 一律落到 `服务内部错误，请查看日志`。这张表就是“每个前端动作都能映射到端点、每个端点错误都能显示”的自检。

---

## 4. Run 状态机

### 4.1 状态与迁移

```text
                 ┌──────────── cancel (queued) ────────────┐
                 │                                          ▼
  POST /runs ─▶ queued ── dispatch ──▶ running ── done ──▶ succeeded
                 │                      │  │
                 │                      │  └── done(cancelled) ──▶ cancelled
                 │                      ├── done(failed) ───────▶ failed
                 │                      ├── worker crashed ─────▶ failed
                 └── restart recovery ──┴─────────────────────▶ failed
```

| 迁移 | 触发者 | 条件 | 副作用 |
|---|---|---|---|
| `∅ → queued` | Shell | 上传成功 | 5 条 Stage 行 `pending`；`meta.json` 初版 |
| `queued → running` | Shell | Worker `ready` 且轮到队首 | `started_at=now`；`stage=null`；下发 `run` |
| `queued → cancelled` | Shell | 取消 | `cancel_requested=true`；`finished_at=now` |
| `running → succeeded` | Shell | `done{status:"succeeded"}` 且产物校验通过 | `finished_at`、`duration_ms`、`num_frames`、产物尺寸/哈希；5 个 Stage 全 `completed`、`progress=100` |
| `running → failed` | Shell | `done{status:"failed"}` / Worker 崩溃 / 派发超时 / 产物校验失败 | `finished_at`、`error`；当前 Stage `failed`，其后 `pending` |
| `running → cancelled` | Shell | `done{status:"cancelled"}` 或取消超时 | `finished_at`；当前 Stage `cancelled`，其后 `pending`；`error=null` |
| `queued/running → failed` | Shell | 服务启动时的恢复扫描 | `error_code="server_restarted"`；`finished_at=now` |

非法迁移一律忽略并记日志（例如重复 `done`、终态后再收到 `stage`），不得回退状态、不得降低进度。

### 4.2 不变量（DB、API、测试都要断言）

1. `status = succeeded` ⇔ `error IS NULL` 且 `finished_at` 非空 且 `glb_size`/`npz_size` 非空 且 5 个 Stage 全 `completed`。
2. `status = failed` ⇒ `error` 非空且 `finished_at` 非空。
3. `status = cancelled` ⇒ `error IS NULL` 且 `finished_at` 非空。
4. `status = queued` ⇒ `started_at IS NULL` 且 `progress = 0`。
5. `progress` 单调不减（同一 Run 内），终态 `succeeded` 恒为 100。
6. `cancel_requested = true` 只可能出现在 `running` 或 `cancelled`。
7. `stage` 非空 ⇔ 至少收到过一个 Stage 事件。
8. 同一 Run 的 `done` 事件最多处理一次；之后的同 `run_id` 事件全部丢弃。

### 4.3 取消语义汇总

- 排队中取消：立即生效，不经过 Worker。
- 运行中取消：协作式，`status` 保持 `running`，`cancel_requested=true`；Worker 确认后变 `cancelled`。
- 取消不是失败：`error` 必须为 `null`，前端显示“已取消”，不显示错误。
- 30 s 未确认：强制杀 Worker，Run 置 `cancelled`（不再写错误），Worker 重启。

### 4.4 Worker 崩溃与启动失败

- Shell 必须记录 Worker 退出码/信号；若退出时存在活动 Run：
  - `status=failed`、`error_code="worker_crashed"`、`error_message` 含 exit code/signal。
  - 当前 Stage `failed`，后续 `pending`。
- Worker 启动/重载超时（§6.9）时没有活动 Run；`health.worker.state` 变 `unavailable`，排队 Run 等 Worker `ready` 后再派发；等待期间 `worker_timeout` 只在派发阶段超时后使用。
- 崩溃重启使用 §6.9 的退避；连续 5 次失败后进入 `unavailable` 并每 60 s 重试一次。

### 4.5 超长视频

- 上传不因时长拒绝；Worker 通过 `max_frames=900` 截断轨道，`num_frames` 记录实际使用帧数。
- 前端可以对 `>30 s` 的输入做提示（可选），但不得因此阻止上传；服务端不返回错误。
- 理由：上游 `_limit_track_frames` 已是截断语义，拒绝需要额外 ffprobe 链路且与“固定参数”冲突。

### 4.6 服务重启恢复

- Shell 启动时执行一次扫描：所有 `queued` / `running` 行改为 `failed`，`error_code="server_restarted"`，`error_message="Server restarted before this run finished."`，`finished_at=now`。
- 排队 Run 同样置 `failed`：v1 不持久化队列顺序，不自动续跑（避免用户看到“重启后偷偷开始跑”）。
- 运行中 Run 的 Stage：当前 `running` 的改 `failed`，其余 `pending` 保持；`progress` 保持最后值。
- 前端在历史列表里看到该 Run 的中文错误文案“服务重启导致任务中断，请重新上传”。

---

## 5. Stage 模型

### 5.1 枚举与顺序

顺序固定，编号即排序：

| # | `name` | 中文标签 | 上游来源 | 说明 |
|---|---|---|---|---|
| 1 | `detection` | 人物检测 | `StageName.DETECTION` | 含 30 fps 转码、YOLO 检测跟踪、自动选人 |
| 2 | `camera` | 相机估计 | `StageName.CAMERA` | `static` 后端也会以 0→100 快速完成 |
| 3 | `feature_extract` | 特征提取 | `StageName.FEATURE_EXTRACT` | SAM-3D-Body tokens |
| 4 | `generation` | 动作生成 | `StageName.GENERATION` | FlowHMR ODE 采样 + npz 落盘 |
| 5 | `glb_export` | GLB 导出 | 无（Worker 合成） | npz → `motion.glb` |

上游的 `preprocess` 与 `sam_extract` **永远不得**出现在 API 或协议中（它们是内部实现细节，见 `GLOSSARY.md`）。

### 5.2 Stage 状态

Run 详情里的 Stage 状态：

| `status` | 含义 | 约束 |
|---|---|---|
| `pending` | 尚未开始 | `progress=0`、`started_at=null`、`finished_at=null` |
| `running` | 进行中 | `0 ≤ progress < 100`、`started_at` 非空 |
| `completed` | 已完成 | `progress=100`、`finished_at` 非空 |
| `failed` | 失败（终态 Run） | `finished_at` 非空；`0 ≤ progress ≤ 100` |
| `cancelled` | 被取消（终态 Run） | `finished_at` 非空 |

终态 Run 的规则：

- `succeeded`：5 个 Stage 全 `completed`。
- `failed`：失败发生的 Stage 为 `failed`，之前的 `completed`，之后的 `pending`。
- `cancelled`：取消发生时正在运行的 Stage 为 `cancelled`（若还没开始任何 Stage，则全 `pending`），之前的 `completed`，之后的 `pending`。

### 5.3 进度

- Stage 进度：Worker 上报 0–100；Shell 对同一 Stage 取 `max`，不得回退。
- Run 总进度：

```text
progress = floor(sum(stage.progress for 5 stages) / 5)
```

  已完成 4 个 Stage、`glb_export` 尚未开始时为 `80`；`succeeded` 时强制 `100`。
- 该公式是唯一算法，Rust 与前端测试都用它断言，不做权重差异。
- 进度只用于展示，不作为断点续跑依据。

### 5.4 Stage 事件与消息

Worker 的 `stage` 事件只允许两种 `status`：`running`、`completed`（见 §6.6）。失败与取消由 `done` 表达，Shell 负责把当前 Stage 置 `failed` / `cancelled`。

`message` 规则：

- 英文、单行、≤500 字符，不得含换行（JSON 字符串里也不能有裸 `\n`，协议按行解析）。
- 允许带计数/尺寸，例如 `Found 1 person(s)`、`GLB written (539888 bytes)`。
- 前端直接显示 `message` 作为技术副文案；主文案用中文 Stage 标签。

---

## 6. Worker stdio JSON-lines 协议

### 6.1 传输与分帧

- 物理通道：Shell 拉起 Worker 子进程，**stdin = 命令**，**stdout = 事件**；stderr 不参与协议。
- 每行恰好一个 JSON 对象，UTF-8，以 `\n` 结尾；不得有多行 JSON、不得有 BOM。
- 单行上限 1 MiB；超过视为协议错误（§6.8）。
- 所有消息必须带 `protocol_version`（整数，当前 `1`）与 `type`（字符串）。
- 未知字段必须忽略（向前兼容）；未知 `type` 回 `error{code:"invalid_message"}`。
- `protocol_version != 1`：Worker 回 `error{code:"unsupported_protocol_version", "fatal":true}` 后以退出码 1 退出；Shell 拒绝通信并把 `worker.last_error` 置为该错误。

### 6.2 消息封套

命令（Shell → Worker）：

```json
{"type": "run", "protocol_version": 1, "cmd_id": "cmd-002", "...": "..."}
```

事件（Worker → Shell）：

```json
{"type": "stage", "protocol_version": 1, "run_id": "…", "...": "..."}
```

- `cmd_id`：命令必填，`[A-Za-z0-9._-]{1,64}`，由 Shell 生成；对应的响应事件必须原样回带（`ready`、`done`、`error`、`pong`）。`stage` 事件不带 `cmd_id`。
- `run_id`：Run 作用域的消息（`run` / `cancel` / `stage` / `done`）必填；`load` / `shutdown` / `ping` 无 `run_id`。
- 事件都带 `timestamp`（§2.2）。

### 6.3 命令

| `type` | 必填字段 | 语义 | 响应 |
|---|---|---|---|
| `load` | `cmd_id` | 加载 Engine。幂等：已加载时立即再回 `ready`；正在加载时 Shell 不得重发，Worker 可忽略重复 `load` | `ready` 或 `error{engine_load_failed}` |
| `run` | `cmd_id`, `run_id`, `video_path`, `output_dir`, `params` | 执行一个 Run | 若干 `stage`，最终恰好一个 `done`（或起步前的 `error`） |
| `cancel` | `cmd_id`, `run_id` | 请求取消当前 Run | 无立即响应；该 Run 终态为 `done{cancelled}`。若无匹配活动 Run → `error{unknown_run}`；Shell 对已终态 Run 的 `unknown_run` 必须忽略 |
| `shutdown` | `cmd_id` | 优雅退出 | 无专门响应；若运行中先 `done{cancelled}`，随后在 10 s 内退出 0 |
| `ping` | `cmd_id` | 心跳 | `pong` |

`run` 命令字段：

| 字段 | 类型 | 约束 |
|---|---|---|
| `video_path` | string | 绝对路径，必须存在、可读；等于 `<output_dir>/input.<ext>` |
| `output_dir` | string | 绝对路径，必须存在且可写；等于 `<MOCAP_OUTPUT_DIR>/runs/<run_id>` |
| `params` | object | 必须与 §1.2 完全一致（键与值）；多一个/少一个/值不同 → `error{invalid_params}` |

`run` 接受后的工件：`<output_dir>/motion.npz`、`<output_dir>/motion.glb`、`<output_dir>/log.txt`；`done` 必须在这些文件原子落盘之后发出。

### 6.4 Worker 状态

```text
spawned ── load ──▶ loading ──(ready 事件)──▶ ready ── run ──▶ running ── done ──▶ ready
   │                   │                              │
   │                   └── engine_load_failed ────────┘（可重试 load）
   └── shutdown ──▶ exited(0)
running ── cancel ──▶ running（协作中止中）── done(cancelled) ──▶ ready
running ── shutdown ──▶ 先取消并 done(cancelled)，再退出
```

规则：

1. Worker 启动后不主动做任何事，等待 `load`；收到 `load` 才开始加载 Engine（`starting` → 加载 1–3 分钟）。
2. `load` 之前收到 `run` → `error{code:"engine_not_loaded"}`（非 fatal）。
3. 一次只能有一个活动 Run；`run` 嵌套 → `error{code:"run_in_progress"}`（非 fatal）。
4. 只有收到 `done` 才回到 `ready`；`done` 之后不得再为该 `run_id` 发 `stage`。
5. `shutdown` 在运行中执行时：先按取消处理（必要时发 `done{cancelled}`），再退出 0；不得直接丢弃活动 Run 而不发 `done`。
6. Worker 崩溃（未发 `done` 就退出）由 Shell 处理（§4.4）。
7. `pong`（以及命令级的 `error`）可以穿插在任何两个事件之间；Shell 不得假设 `stage` 与 `done` 之间没有其他消息。

### 6.5 事件封套与 `ready` / `pong`

`ready`：

```json
{
  "type": "ready",
  "protocol_version": 1,
  "cmd_id": "cmd-001",
  "worker_version": "0.1.0",
  "engine": {
    "camera_backend": "pi4",
    "detector": "yolo26m",
    "device": "cuda"
  },
  "timestamp": "2026-12-05T15:35:11.020Z"
}
```

- `camera_backend` ∈ `pi4 | vggt | simplevo | static`。
- `device` ∈ `cuda | cpu`。
- `worker_version`：`worker/` 包的 semver 字符串，v1 只用于展示与排障。

`pong`：

```json
{"type": "pong", "protocol_version": 1, "cmd_id": "cmd-009", "timestamp": "2026-12-05T15:40:00.001Z"}
```

### 6.6 `stage` 事件

```json
{
  "type": "stage",
  "protocol_version": 1,
  "run_id": "3f2b1c9e-8a4d-4f6b-9c0e-1d2a3b4c5d6e",
  "stage": "generation",
  "status": "running",
  "progress": 50,
  "message": "ODE sampling done, exporting",
  "timestamp": "2026-12-05T15:37:02.311Z"
}
```

规则：

- `stage` ∈ §5.1 的 5 个值；`status` ∈ `running | completed`。
- 每个 Stage 的第一次事件必须是 `status:"running"`、`progress` 从 `0` 开始；最后一次必须是 `status:"completed"`、`progress=100`。
- 同一 Stage 的 `progress` 单调不减；中间可以跳变（例如 0 → 60 → 100）。
- Stage 必须按 §5.1 顺序串行：下一个 Stage 的第一次事件必须晚于上一个 Stage 的 `completed`。v1 禁止并行 Stage。
- `glb_export` 由 Worker 在 `generation` 完成后立即合成，通常只有 `running@0` 与 `completed@100` 两条事件。
- 上游的 `preprocess` / `sam_extract` 事件必须被吞掉，不得转发。
- 允许重复投递（网络/重启语义不存在，但实现可能重试）；Shell 按“取 max、保留最新 message”合并。

### 6.7 `done` 事件

成功：

```json
{
  "type": "done",
  "protocol_version": 1,
  "cmd_id": "cmd-002",
  "run_id": "3f2b1c9e-8a4d-4f6b-9c0e-1d2a3b4c5d6e",
  "status": "succeeded",
  "error": null,
  "num_frames": 151,
  "fps": 30,
  "duration_ms": 45231,
  "artifacts": {
    "glb": {"file": "motion.glb", "size_bytes": 539888, "sha256": "…64 hex…"},
    "npz": {"file": "motion.npz", "size_bytes": 1245600, "sha256": "…64 hex…"}
  },
  "timestamp": "2026-12-05T15:37:38.235Z"
}
```

失败：

```json
{
  "type": "done",
  "protocol_version": 1,
  "cmd_id": "cmd-002",
  "run_id": "…",
  "status": "failed",
  "error": {"code": "inference_failed", "message": "CUDA out of memory"},
  "num_frames": null,
  "fps": null,
  "duration_ms": 12034,
  "artifacts": null,
  "timestamp": "…"
}
```

取消：

```json
{
  "type": "done", "protocol_version": 1, "cmd_id": "cmd-002", "run_id": "…",
  "status": "cancelled", "error": null, "num_frames": null, "fps": null,
  "duration_ms": 3012, "artifacts": null, "timestamp": "…"
}
```

规则：

- 每个被接受的 `run` 恰好一个 `done`；`status` ∈ `succeeded | failed | cancelled`。
- `succeeded` 时 `error=null`、`artifacts` 两项齐全、`num_frames ≥ 1`、`fps=30`。
- `failed` 时 `error` 非空，码见 §3.6；`message` 单行、≤500 字符。
- `cancelled` 时 `error=null`、`artifacts=null`。
- `artifacts.*.file` 必须是 Run 目录内的相对文件名（`motion.glb` / `motion.npz`），不得是绝对路径或含 `..`。
- `duration_ms` 从收到 `run` 命令到工件落盘完成，整数毫秒。

### 6.8 `error` 事件

用于“命令没法开始”或进程级错误，不用于 Run 的失败（Run 失败走 `done{failed}`）：

```json
{
  "type": "error",
  "protocol_version": 1,
  "cmd_id": "cmd-010",
  "run_id": null,
  "code": "run_in_progress",
  "message": "A run is already in progress",
  "fatal": false,
  "timestamp": "2026-12-05T15:37:02.311Z"
}
```

| `code` | 场景 | `fatal` |
|---|---|---|
| `invalid_message` | JSON 解析失败 / 行超长 / 未知 `type` | false |
| `unsupported_protocol_version` | 版本不是 1 | true |
| `engine_not_loaded` | `run` 早于 `ready` | false |
| `engine_load_failed` | `load` 失败（可重试） | false |
| `run_in_progress` | 并发 `run` | false |
| `invalid_params` | `params` 不匹配 §1.2 / 路径非法 | false |
| `unknown_run` | `cancel` 的 run id 不是当前活动 Run | false |
| `internal_error` | Worker 内部不可恢复错误 | true |

`fatal=true` 表示 Worker 即将或已经不可继续使用；Shell 应重启 Worker。
`cmd_id` 在命令本身无法解析时为 `null`，其余情况必须回带原命令的 `cmd_id`。

### 6.9 监督时序（Shell 侧，工单 09 实现）

| 场景 | 时限 | 超时行为 |
|---|---|---|
| spawn → `ready`（含 1–3 min 模型加载） | 300 s | 杀进程，`worker_timeout`，按退避重试 |
| `ping` → `pong`（空闲） | 10 s（每 15 s 发一次） | 认为 Worker 卡死，杀进程重启 |
| 派发 `run` → 第一条 `stage` | 120 s | 杀进程；该 Run `failed{worker_timeout}` |
| `done` 到达时校验工件 | 立即 | 文件缺失/大小或 sha256 不符 → `failed{artifact_missing}`，杀进程并重启 |
| `cancel` → 该 Run `done` | 30 s | 杀进程；Run `cancelled` |
| `shutdown` → 进程退出 | 10 s | `SIGTERM`，再 2 s 后 `SIGKILL` |
| 崩溃重启退避 | 1, 2, 4, 8, 16, 30 s | 连续 5 次失败 → `unavailable`，之后每 60 s 重试 |

Shell 对 stdout 的容错：单行解析失败时写入 `<MOCAP_OUTPUT_DIR>/shell.log` 并忽略，**不得**因此杀掉 Worker（除非该行超过 1 MiB 连续出现）；但测试必须断言协议流中零个非 JSON 行。

### 6.10 stdout 纪律（关键实现约束）

上游 FlowHMR 大量使用 `print()`（`v2m_inference.py`、`VideoProcessor`），这些输出默认走 fd 1，与协议通道冲突。Worker 必须：

1. 启动时 `dup()` 一份原始 fd 1 作为协议写端，此后所有协议消息只写这个 fd。
2. 把进程 fd 1 与 fd 2 重定向到日志文件：空闲时 `<MOCAP_OUTPUT_DIR>/worker.log`，每次 `run` 开始时改指向 `<run_dir>/log.txt`（append），`done` 后切回。
3. 不得使用 `print()` 写协议；不得让第三方库的 `print` 落到原始 stdout。

推荐实现：

```python
proto_fd = os.dup(1)                       # 协议专用
proto = os.fdopen(proto_fd, "w", buffering=1, encoding="utf-8")
log_fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
os.dup2(log_fd, 1); os.dup2(log_fd, 2)     # 上游 print / stderr 全部进日志
proto.write(json.dumps(msg, ensure_ascii=False) + "\n")
```

Python 的 `sys.stdout` 在 `dup2` 后仍指向 fd 1，因此第三方 `print` 自动进日志；协议写入必须走 `proto`。

### 6.11 协议测试义务（工单 08）

用 fake engine（不加载 torch）至少覆盖：

- `load` → `ready`；`load` 幂等；`run` before `load` → `engine_not_loaded`。
- 正常 Run：5 个 Stage 顺序、单调、`done{succeeded}`、工件存在。
- 失败 Run：`done{failed}` + 错误码；进程保持可用。
- 取消：`run` 中途 `cancel` → `done{cancelled}`，进程回到 `ready`。
- 并发 `run` → `run_in_progress`。
- 未知命令 / 坏 JSON → `invalid_message` 且继续。
- `ping` → `pong`；`shutdown` → 退出码 0。
- stdout 零非协议行（断言日志被重定向）。

---

## 7. Run 目录布局

### 7.1 树

```text
<MOCAP_OUTPUT_DIR>/
├── mocap.db                     # SQLite（§8）
├── worker.log                   # Worker 空闲期 stdout/stderr
├── shell.log                    # Shell 自身日志（含丢弃的坏协议行）
└── runs/
    └── <run_id>/
        ├── input.mp4            # 或 input.mov；上传原始字节
        ├── motion.npz           # Worker 产物（中间产物，API 可选下载）
        ├── motion.glb           # Worker 产物（交付物，API 下载/预览）
        ├── log.txt              # 本次 Run 的 Worker stdout+stderr（UTF-8, append）
        ├── meta.json            # Shell 写的状态快照（§7.4）
        └── work/                # Worker 私有中间目录（可删、不对外）
            └── input/…          # 上游 bbox/camera/feature 缓存
```

### 7.2 所有权与原子性

| 路径 | 写入者 | 规则 |
|---|---|---|
| `input.<ext>` | Shell | 先写 `.part`，fsync 后 `rename`；上传失败删除 |
| `motion.npz` / `motion.glb` | Worker | 先写 `<name>.tmp`（同目录），fsync 后 `os.replace`；失败不留半成品 |
| `log.txt` | Worker | `O_APPEND` 打开；Shell 不写 |
| `meta.json` | Shell | 先写 `meta.json.tmp`，fsync 后 `os.replace`；见 7.4 |
| `work/` | Worker | 成功后可整体删除；失败/取消时保留供排障；Shell 永不对外提供 |

### 7.3 `log.txt`

- Worker 在 Run 开始时写入一行 banner：
  `=== run <run_id> start 2026-12-05T15:36:53.004Z ===`，结束写 `=== run <id> end status=succeeded duration_ms=45231 ===`。
- 内容包含阶段进度行与失败时的完整 traceback。
- 编码 UTF-8；不得截断（v1 不轮转）。
- 前端不读取该文件；排障靠 SSH/文件系统。

### 7.4 `meta.json`

Shell 在创建 Run 时写初版，在 `running` 迁移与终态迁移时重写。它是人读快照，**不是** API 的事实来源（SQLite 才是）；两者不一致时以 SQLite 为准。

```json
{
  "run_id": "3f2b1c9e-8a4d-4f6b-9c0e-1d2a3b4c5d6e",
  "filename": "example.mp4",
  "video_stem": "example",
  "input": {
    "file": "input.mp4",
    "size_bytes": 12345678,
    "sha256": "…64 hex…"
  },
  "status": "succeeded",
  "stage": "glb_export",
  "progress": 100,
  "created_at": "2026-12-05T15:36:52.120Z",
  "started_at": "2026-12-05T15:36:53.004Z",
  "finished_at": "2026-12-05T15:37:38.235Z",
  "params": {"seed": 0, "cfg_scale": 1.0, "steps": 20, "max_frames": 900,
             "detector": "yolo26m", "camera": "auto", "person_selection": "auto"},
  "engine": {"camera_backend": "pi4", "detector": "yolo26m", "worker_version": "0.1.0"},
  "result": {
    "num_frames": 151,
    "fps": 30,
    "duration_ms": 45231,
    "artifacts": {
      "glb": {"file": "motion.glb", "size_bytes": 539888, "sha256": "…64 hex…"},
      "npz": {"file": "motion.npz", "size_bytes": 1245600, "sha256": "…64 hex…"}
    }
  },
  "error": null
}
```

规则：

- 所有字段始终存在；未知值用 `null`。
- `result` 在非成功态为 `null`。
- `error` 与 API 的 `RunSummary.error` 同构。
- `input.sha256` 由 Shell 在上传流中计算。
- 示例见 [`fixtures/run-meta.json`](fixtures/run-meta.json)。

### 7.5 磁盘与清理

- v1 不自动清理；`DELETE /api/runs/{id}` 删除整个 Run 目录。
- 磁盘估算：输入 500 MB 上限 + 每 900 帧 GLB ≈ 1.2 MB + npz ≈ 数 MB + `work/` 缓存（可能数十 MB）。`work/` 在成功后删除可显著减少占用。

---

## 8. SQLite schema 与迁移

### 8.1 文件与 PRAGMA

- 文件：`MOCAP_DB_PATH`，默认 `<MOCAP_OUTPUT_DIR>/mocap.db`。
- 每个连接建立后必须执行：

```sql
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;
PRAGMA synchronous = NORMAL;
```

### 8.2 迁移

- 使用 `sqlx::migrate!`，迁移文件放在 `server/migrations/NNNN_<name>.sql`。
- v1 初始迁移名为 `server/migrations/0001_init.sql`，内容即 §8.3+§8.4。
- 已应用的迁移文件不得修改；新增变更只能追加 `0002_…`。
- 启动时自动迁移，失败则 Shell 退出非 0（健康检查不可用）。

### 8.3 `runs`

```sql
CREATE TABLE runs (
    id                TEXT PRIMARY KEY,
    filename          TEXT NOT NULL,
    video_stem        TEXT NOT NULL,
    input_ext         TEXT NOT NULL CHECK (input_ext IN ('mp4','mov')),
    input_sha256      TEXT NOT NULL,
    size_bytes        INTEGER NOT NULL CHECK (size_bytes > 0),
    status            TEXT NOT NULL CHECK (status IN
                        ('queued','running','succeeded','failed','cancelled')),
    stage             TEXT CHECK (stage IS NULL OR stage IN
                        ('detection','camera','feature_extract','generation','glb_export')),
    progress          INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    cancel_requested  INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0,1)),
    error_code        TEXT,
    error_message     TEXT,
    created_at        TEXT NOT NULL,
    started_at        TEXT,
    finished_at       TEXT,
    num_frames        INTEGER CHECK (num_frames IS NULL OR num_frames > 0),
    fps               INTEGER NOT NULL DEFAULT 30 CHECK (fps = 30),
    duration_ms       INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0),
    camera_backend    TEXT CHECK (camera_backend IS NULL OR camera_backend IN
                        ('pi4','vggt','simplevo','static')),
    params_json       TEXT NOT NULL,
    glb_size          INTEGER CHECK (glb_size IS NULL OR glb_size > 0),
    glb_sha256        TEXT,
    npz_size          INTEGER CHECK (npz_size IS NULL OR npz_size > 0),
    npz_sha256        TEXT,
    worker_version    TEXT,

    CONSTRAINT runs_error_pair CHECK ((error_code IS NULL) = (error_message IS NULL)),
    CONSTRAINT runs_glb_pair   CHECK ((glb_size IS NULL) = (glb_sha256 IS NULL)),
    CONSTRAINT runs_npz_pair   CHECK ((npz_size IS NULL) = (npz_sha256 IS NULL)),
    CONSTRAINT runs_terminal   CHECK ((status IN ('succeeded','failed','cancelled'))
                                      = (finished_at IS NOT NULL)),
    CONSTRAINT runs_success_artifacts CHECK
        (status <> 'succeeded' OR (glb_size IS NOT NULL AND npz_size IS NOT NULL))
);

CREATE INDEX idx_runs_created_at ON runs (created_at DESC, id DESC);
CREATE INDEX idx_runs_status     ON runs (status);
```

字段说明：

- `input_sha256`：上传流中计算，用于排障与去重诊断；不在 API 暴露。
- `params_json`：§1.2 的规范 JSON（键排序、无空格），与 `run` 命令一致。
- `error_code` / `error_message`：`failed` 时非空，其余为空；对应 API 的 `error` 对象。
- `glb_*` / `npz_*`：产物尺寸与 sha256；非成功态为空。
- `stage`：当前/最后 Stage；`queued` 为 `NULL`。
- 时间列均存 §2.2 格式的 TEXT。

### 8.4 `run_stages`

```sql
CREATE TABLE run_stages (
    run_id      TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    name        TEXT NOT NULL CHECK (name IN
                    ('detection','camera','feature_extract','generation','glb_export')),
    position    INTEGER NOT NULL CHECK (position BETWEEN 0 AND 4),
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN
                    ('pending','running','completed','failed','cancelled')),
    progress    INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    message     TEXT NOT NULL DEFAULT '',
    started_at  TEXT,
    finished_at TEXT,
    PRIMARY KEY (run_id, name),
    UNIQUE (run_id, position)
) WITHOUT ROWID;
```

每个 Run 恰好 5 行，`position` 与 §5.1 顺序一致；创建 Run 时一次性插入。

### 8.5 写入点

| 事件 | 事务内容 |
|---|---|
| 创建 Run | `INSERT runs`（queued）+ 5 条 `run_stages`（pending） |
| 派发 | `UPDATE runs SET status='running', started_at=now` |
| 收到 `stage` | `UPDATE run_stages SET status, progress=max(progress,?), message, started_at/finished_at`；`UPDATE runs SET stage=?, progress=?` |
| `done` 校验通过 | 更新产物列、`num_frames`、`duration_ms`、`worker_version`、终态；5 个 Stage 收尾 |
| 取消排队 | `UPDATE runs SET cancel_requested=1, status='cancelled', finished_at=now` |
| 取消运行中 | `UPDATE runs SET cancel_requested=1` |
| Worker 崩溃 | 活动 Run `status='failed'`、`error_code='worker_crashed'`、当前 Stage `failed` |
| 删除 | `DELETE runs`（级联 Stage），在目录删除成功之后 |

事务边界：一个状态迁移一个事务；不得把等待 Worker、写文件、计算 sha256 放进数据库事务。

### 8.6 DB → API 投影

| API 字段 | 来源 |
|---|---|
| `status` | `runs.status` |
| `stage` | `runs.stage` |
| `progress` | `runs.progress` |
| `error` | `error_code`/`error_message` 组装，二者皆空为 `null` |
| `artifacts.*.available` | `glb_size IS NOT NULL` / `npz_size IS NOT NULL` |
| `stages[]` | `run_stages ORDER BY position` |
| `params` | `params_json` 反序列化 |

### 8.7 恢复扫描

Shell 启动、迁移完成后立即执行（一个事务）：

```sql
UPDATE run_stages
   SET status='failed', finished_at=:now
 WHERE status='running'
   AND run_id IN (SELECT id FROM runs WHERE status IN ('queued','running'));

UPDATE runs
   SET status='failed',
       error_code='server_restarted',
       error_message='Server restarted before this run finished.',
       finished_at=:now
 WHERE status IN ('queued','running');
```

先收尾 Stage 再改 Run 状态：顺序反过来会先清掉 `running`/`queued`，第二句就找不到要收尾的 Stage。其后的 `pending` Stage 保持不变。

---

## 9. GLB 契约

本节与 [`research/glb-export.md`](../../.scratch/video-to-glb-v1/research/glb-export.md) §1.3 一致；研究文档给出实现细节与实测数字，本节给出可测试的硬约束。

### 9.1 文件与命名

- Run 目录内：`motion.glb`（固定名，不随视频名变化）。
- 下载文件名：`{video_stem}_flowhmr.glb`。
- MIME：`model/gltf-binary`。
- 同输入 + 同导出器版本 → 逐字节相同（JSON 中不得出现时间戳、随机数、绝对路径）。

### 9.2 内容不变量

| 项 | 约束 |
|---|---|
| 容器 | glTF 2.0 GLB；`asset.version = "2.0"`；`asset.generator = "mocap_studio"` |
| 场景 | 1 个 scene；根节点 `SMPL_H`（无变换，children = `[Pelvis]`）+ `SMPL_H_body`（mesh + skin） |
| 关节 | 恰好 52 个 joint 节点，SMPL-H kintree 顺序；名字取 `FlowHMR/flowhmr/core/export/fbx_utils.py:27` 的语义名（`Pelvis`、`L_Hip`、…） |
| skin | 恰好 1 个；`joints` 52 项；`skeleton` 指向 `Pelvis`；`inverseBindMatrices` 为 52 个 `MAT4` |
| 网格 | 1 个 mesh、1 个 primitive、`mode=4`；6890 顶点 / 13776 三角面（SMPL-H neutral） |
| 顶点属性 | `POSITION`(VEC3 float32, 带 min/max)、`NORMAL`(VEC3 float32)、`JOINTS_0`(VEC4 ubyte)、`WEIGHTS_0`(VEC4 float32, 归一化，每顶点 top-4 重归一化，零权重槽位关节号=0)；无 `TEXCOORD`/`COLOR`/morph |
| 索引 | `SCALAR` uint16（6890 顶点时）；`target=34963` |
| 材质 | 1 个 `pbrMetallicRoughness`：`baseColorFactor≈[0.78,0.72,0.66,1.0]`、`metallicFactor=0`、`roughnessFactor=0.85`、`doubleSided=true`；无贴图 |
| 动画 | 恰好 1 个 `animation`，`name="motion"`；53 条 channel = 52 条 `rotation` + 1 条 `Pelvis.translation`；`interpolation="LINEAR"`；所有帧都有关键帧 |
| 时间 | `t_i = i / 30` 秒，`i=0..F-1`；时长 `(F-1)/30`；`input` accessor 带 min/max |
| 坐标 | 米、Y-up、+Z 朝前；**不做**任何额外旋转（npz 已烘焙 180°Y） |
| 根位移 | `Pelvis.translation = J_rest[0] + trans[i]`（`trans` 是相对 rest 骨盆的偏移，不是世界坐标） |
| 四元数 | 逐帧符号连续（相邻帧 `dot<0` 时取反），避免插值翻转 |
| 地面 | 上游在保存 npz 前已把首帧最低点贴到 y=0；GLB 不再二次贴地 |
| 体积 | 900 帧约 1.1–1.2 MB（含 NORMAL）；单文件 ≤ 4 GiB 检查保留 |

### 9.3 动画细节

- `F = npz["num_frames"]`（若缺省用 `poses.shape[0]`），`fps = 30`。
- 单帧（`F=1`）允许：`times=[0]`。
- 每关节每帧四元数来自 `poses (T,52,3)` 轴角 → 旋转矩阵 → 四元数（与 `smplh_glb.py` 的 `quats_from_matrices` 一致）。
- `Pelvis` 的 rest translation 是 `offsets[0]`；动画 translation channel 覆盖它，因此首帧位置由 `J_rest[0] + trans[0]` 决定。
- 不导出 `pitch`/`yaw`/骨骼缩放；不导出相机、灯光、纹理。

### 9.4 错误处理

| 情况 | 处理 |
|---|---|
| `poses` 关节数 ≠ 52 | `done{failed, error.code="unsupported_joint_count"}`，消息含实际值 |
| npz 缺键 / 形状不符 / `poses`、`trans`、`betas` 含 NaN/Inf | `motion_invalid`（导出前整体 `np.isfinite`） |
| npz 不存在 | `motion_missing` |
| body model 不存在 | `body_model_missing` |
| body model 不可解码 / 数组形状错 / 权重行和非法 | `body_model_invalid` |
| top-4 权重裁剪损失 > 1e-2 或存在零权重顶点 | `skin_weights_invalid` |
| 输出目录不可写 / 原子写失败 | `write_failed` |
| 输出 > 4 GiB 或其他未分类异常 | `glb_export_failed`（4 GiB 在 v1 不会发生，保留检查） |

以上 code 与 [`worker/glb/README.md`](../../worker/glb/README.md) 的错误码表一一对应；Worker 把 `GlbExportError.code` 原样放进 `done.error.code`，不得改写或二次包装（原始异常信息放 `message`）。

### 9.5 验收命令（工单 06 / 11 共用）

```bash
# 结构 + 内容
python3 -c "
import json,struct
b=open('output/runs/<id>/motion.glb','rb').read()
assert b[:4]==b'glTF'
n=struct.unpack_from('<I',b,12)[0]
d=json.loads(b[20:20+n])
assert d['asset']['version']=='2.0'
assert len(d['skins'][0]['joints'])==52
assert d['animations'][0]['name']=='motion'
print('ok', len(b))
"

# Khronos validator（npm 已可用）
(cd .scratch/video-to-glb-v1/research/probe && npm install --no-save gltf-validator)
node .scratch/video-to-glb-v1/research/probe/validate.cjs output/runs/<id>/motion.glb   # 期望 0 error / 0 warning

# Blender 5.3 逐帧蒙皮误差 < 1e-5 m
blender -b --factory-startup -P .scratch/video-to-glb-v1/research/probe/check_glb_blender.py
```

---

## 10. NPZ 契约

### 10.1 输入（Worker 产出，GLB 导出器消费）

| 键 | 形状 / 类型 | 必需 | 说明 |
|---|---|---|---|
| `poses` | `(T, 52, 3)` 或 `(T, 156)` float32 | 是 | 轴角；已烘焙 180°Y |
| `trans` | `(T, 3)` float32 | 是 | 相对 rest 骨盆的偏移 |
| `betas` | `(1, 16)` float32 | 是 | 中性体型 |
| `mocap_framerate` | 标量 30 | 否 | 缺省 30 |
| `num_frames` | 标量 `T` | 否 | 缺省 `poses.shape[0]` |
| `gender` | `"neutral"` | 否 | 只用于日志 |
| `Rh` / `foot_contacts` / `local_joints_positions` / `smooth_root_pos` / `pelvis_world` | 同上游 | 否 | 导出器忽略 |

- 文件名：Run 目录内固定 `motion.npz`（上游中间名 `<video_name>_seed0_origin.npz` 由 Worker 原子改名/移动）。
- 导出器必须容忍额外键，忽略未知键。
- 导出器不得修改输入 npz。

### 10.2 下载

`GET /api/runs/{id}/artifact/npz`，Filename `{video_stem}_flowhmr.npz`，MIME `application/octet-stream`。v1 前端可以不展示该入口。

---

## 11. Fixtures 与契约自检

### 11.1 清单

所有样例在 [`fixtures/`](fixtures/README.md)：

| 文件 | 用途 | 主要使用方 |
|---|---|---|
| `run-create-response.json` | `POST /api/runs` 的 `201`（queued） | 09 / 10 |
| `run-detail-running.json` | `GET /api/runs/{id}` 运行中 | 09 / 10 |
| `run-detail-succeeded.json` | 成功终态 | 09 / 10 |
| `run-detail-failed.json` | 失败终态 | 09 / 10 |
| `run-list.json` | `GET /api/runs` | 09 / 10 |
| `error-not-found.json` | 统一错误体 | 09 / 10 |
| `error-payload-too-large.json` | 413 错误体 | 09 / 10 |
| `error-worker-unavailable.json` | 503 错误体 | 09 / 10 |
| `health-ready.json` | 健康 | 09 / 10 |
| `health-degraded.json` | 降级 | 09 / 10 |
| `run-meta.json` | `meta.json` 快照 | 09 / 11 |
| `worker-ready.json` | `ready` 事件 | 08 / 09 |
| `worker-stage.json` | `stage` 事件 | 08 / 09 |
| `worker-done.json` | `done` 事件 | 08 / 09 |
| `worker-error.json` | `error` 事件 | 08 / 09 |
| `worker-session.jsonl` | 完整会话（命令 + 事件） | 08 / 09 的 fake worker 测试 |

### 11.2 校验

```bash
python3 docs/spec/fixtures/validate.py
```

脚本仅用标准库，逐项断言：JSON 合法、枚举合法、Run 不变量（§4.2）、Stage 顺序与进度公式（§5）、协议封套与字段（§6）、`meta.json` 结构（§7.4）、错误体恰好 `{code,message}`。任何一条不满足都以非 0 退出并打印文件名与断言。

### 11.3 评审自检

自检记录（2026-12-05）：`python3 docs/spec/fixtures/validate.py` → `OK: 929 checks passed`。

- [x] 每个前端动作都能在 §3.7 找到端点。
- [x] §3.5 + §3.6 的每个 `code` 都有中文文案；前端没有“无文案”分支。
- [x] 每个端点的失败路径都能用一个 §3.5 的 `code` 表达。
- [x] Worker 的每条 `stage` / `done` / `error` 都能被 Shell 映射到 §4 的状态迁移。
- [x] `fixtures/validate.py` 通过。
- [x] 契约与工单 06 / 08 / 09 / 10 的 Acceptance Criteria 无冲突。

人工评审（本工单验收项）仍需 Shell / Worker / 前端实现负责人确认；本文的任何改动按 §13 的流程走。

---

## 12. 范围外能力（v1 不实现）

以下能力不得出现在本契约的端点、字段或 Stage 中（与 `map.md` 的 Out of scope 一致）：

- 参数面板：seed / steps / cfg / 相机 / 检测器 / 最大帧数一律固定（§1.2）。
- 手动选人、候选人 UI、`person_selector` 交互。
- 骨骼重定向（Mixamo / UE / VRM）、FBX / BVH / VMD / VRMA 导出、`.bvh` 端点。
- 长视频（>900 帧）、实时/流式进度（SSE / WebSocket）、断点续跑。
- 物理后处理（RGBMocap / Kimodo）开关、Pi4/VGGT 运行时切换 UI。
- 账号、多用户、公网、鉴权、限流、配额。
- CLI 与 rust-embed 单二进制。
- 模型训练 / GRPO / PHC 仿真。
- 预览端的美术编辑、材质切换、骨骼可视化开关。

---

## 13. 变更管理

1. **协议**：任何破坏性改动（删字段、改语义、改枚举）必须把 `protocol_version` 升到 2，并同步改本文、fixtures、Shell 与 Worker。新增可选字段/事件不升版本。
2. **HTTP**：v1 内只允许新增可选字段、新增端点；不得改已有字段含义。破坏性变更等同新 major，需重开 wayfinder 工单。
3. **DB**：只允许追加迁移；不得编辑已应用迁移。迁移必须能对既有数据无损执行。
4. **GLB**：动画名、joint 数、节点语义、坐标系是兼容性承诺；改变它们要升 GLB 契约版本并在 `docs/adr/` 记录。
5. **流程**：改本文 → 改 fixtures → `python3 docs/spec/fixtures/validate.py` → 在相关工单 Answer 里注明。

---

## 14. 已定取舍（评审要点）

这些是契约起草时做的判断，逐条列出以便评审：

1. **`input.<ext>` 而非永远 `input.mp4`**：保留真实扩展名，避免 MOV 内容伪装成 MP4；`example.mp4` 的主路径仍与验收要求一致。
2. **超长视频截断而不是拒绝**：复用上游 `max_frames=900` 语义，避免在 Shell 引入 ffprobe 与另一套错误路径。
3. **取消不引入 `cancelling` 状态**：用 `cancel_requested` 布尔 + `running` 表达，保持 5 个状态的状态机；前端显示“取消中…”。
4. **重启时排队 Run 也置 failed**：v1 不持久化队列顺序，避免重启后“自动开始跑”不可预期。
5. **Run 失败与协议错误分离**：Run 的失败永远走 `done{failed}`，`error` 只表示命令没开始 / 进程不可用，避免 Shell 收到双重终态。
6. **`error` 拆成 `error_code` / `error_message`**：比单列 `error` 更利于索引与前端映射；API 仍返回嵌套对象。
7. **两张表（`runs` + `run_stages`）**：`runs.stage` 只表示当前 Stage，5 个 Stage 的进度/时间在 `run_stages`，否则刷新页面后无法还原阶段视图。
8. **Shell 写 `meta.json`，Worker 只写产物与 `log.txt`**：状态与错误的事实来源在 Shell；Worker 不重复写状态。
9. **服务端/Worker 消息用英文，UI 文案按 `code` 映射中文**：避免把面向用户的文案散落在 Rust 与 Python 两处，且错误码可稳定测试。
10. **`preview` 与 `artifact/glb` 分开**：前者 `inline` 供 three.js，后者 `attachment` 供下载；同一文件，不同 `Content-Disposition`。
11. **不实现 Range / ETag**：单文件约 1 MB，收益低；显式声明避免前端误以为支持 206。
12. **Stage 进度等权平均**：与上游 web demo 一致，简单可测；generation 慢并不会让进度长时间卡在 20%，因为其内部有 0/50/70/100 多个回调。
13. **Worker 未就绪时拒绝上传（503）而不是排队**：避免“上传成功但永不执行”的孤儿 Run；代价是模型加载的 1–3 分钟内前端只能看到“稍后重试”，由健康横幅解释原因。

---

## 15. 参考

- 上游阶段与进度回调：`FlowHMR/flowhmr/pipeline/v2m_inference.py`（`StageName`、`process_video`、`save_fbx`）
- 上游网页 demo 的阶段/取消/恢复语义：`FlowHMR/tools/web/server.py`（`STAGES`、`run_job`、重启恢复）
- GLB 导出路线与验证：`.scratch/video-to-glb-v1/research/glb-export.md`
- 运行时与权重：`.scratch/video-to-glb-v1/research/env-provisioning.md`
- 术语：`GLOSSARY.md`
- 架构决策：`docs/adr/0001-rust-shell-python-worker.md`、`docs/adr/0002-pure-python-glb-export.md`
