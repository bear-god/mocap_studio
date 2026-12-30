# mocap_studio

私有、本机的视频动捕生产线：把一段普通视频转换为可直接使用的三维人体动作，交付带 SMPL-H 52 关节骨架、蒙皮网格与 30 fps 动画的 GLB 文件。

技术构成：React + Vite + three.js 网页、Rust 外壳（HTTP API、SQLite 状态、串行队列与 Worker 监督）、常驻 Python Worker（调用 FlowHMR 推理）、纯 Python GLB 导出器。v1 面向本机单用户，输入限制为 MP4 / MOV、500 MB、900 帧，自动选择最长轨迹人物。

## 架构

```text
┌─────────────────────────────┐
│ 浏览器（React + three.js）   │
│ 上传 / 进度 / 预览 / 下载     │
└──────────────┬──────────────┘
               │ HTTP /api + 静态站点 web/dist
               ▼
┌─────────────────────────────┐       ┌───────────────────────────┐
│ Rust 外壳（mocap-server）    │──────▶│ SQLite mocap.db            │
│ API / 状态机 / 串行队列       │       │ output/runs/<run_id>/      │
│ Worker 监督与超时/重启        │       └───────────────────────────┘
└──────────────┬──────────────┘
               │ stdin/stdout JSON-lines v1
               ▼
┌─────────────────────────────┐
│ Python Worker（常驻进程）    │
│ 加载 FlowHMR Engine 一次      │
│ 推理 → motion.npz → motion.glb│
└──────────────┬──────────────┘
               ▼
┌─────────────────────────────┐
│ FlowHMR Engine（engine/）    │
│ YOLO26m / SAM-3D / FlowHMR  │
│ 权重与 Python 3.11 venv      │
└─────────────────────────────┘
```

一次 Run 固定经过五个 Stage：`detection`（人物检测）→ `camera`（相机估计）→ `feature_extract`（特征提取）→ `generation`（动作生成）→ `glb_export`（GLB 导出）。Run 总进度为五个 Stage 进度的等权平均；接口、状态机、协议与 GLB 约束以 [`docs/spec/v1-contracts.md`](./docs/spec/v1-contracts.md) 为准。交付产物为 GLB，`motion.npz` 是中间产物。

## 快速开始

### 1. 准备推理运行时

前置条件：Arch Linux、NVIDIA GPU（显存 ≥ 12 GB，本机 RTX 4090 24 GB）、`git`、`uv`、`python3`、`node`、`pnpm`、`cargo`、`curl`；验收渲染与回读另需 Blender 5.3。完整准备流程、权重清单与实测耗时见 [`docs/setup.md`](./docs/setup.md)。

```bash
git submodule update --init FlowHMR
python scripts/provision.py
python scripts/smoke.py
python scripts/provision.py --check
```

`scripts/provision.py` 幂等，可重复执行；产物落在被根 `.gitignore` 排除的 `engine/`（本机约 15 GB，其中 venv 6.2 GB、上游运行时副本 4.5 GB 与权重）。

### 2. 构建网页与外壳

```bash
(cd web && pnpm install && pnpm build)
(cd server && cargo build)
```

### 3. 启动服务

在仓库根目录执行：

```bash
MOCAP_ENGINE_ROOT="$PWD/engine/flowhmr" \
MOCAP_WORKER_PYTHON="$PWD/engine/.venv/bin/python" \
MOCAP_OUTPUT_DIR="$PWD/output" \
MOCAP_WEB_DIST="$PWD/web/dist" \
MOCAP_BIND=127.0.0.1:8787 \
./server/target/debug/mocap-server
```

Shell 启动后拉起 Worker 并加载 Engine（本机实测约 11 秒，契约就绪超时 300 秒）。`GET http://127.0.0.1:8787/api/health` 返回 `status: "ok"` 且 `worker.state: "ready"` 后，浏览器打开 `http://127.0.0.1:8787`。环境变量完整说明见[接口契约 §1.4](./docs/spec/v1-contracts.md#14-共享环境变量) 与 [`docs/setup.md`](./docs/setup.md#shell-与-worker-环境变量)。

### 4. 网页流程

1. 在“上传视频”选择 `engine/flowhmr/assets/example/example.mp4`（151 帧、30 fps）。
2. 页面轮询 Run 详情，显示五个 Stage 的状态与进度；完成后总计 100%。
3. 完成态显示 three.js 预览并自动循环播放 `motion` 动画。
4. 点击“下载 GLB”得到 `example_flowhmr.glb`；Run 目录位于 `output/runs/<run_id>/`，包含 `input.mp4`、`motion.npz`、`motion.glb`、`log.txt` 与 `meta.json`。

本机 Pi4 权重未落位且 Engine venv 无 `pycolmap`，Worker 按契约 §1.3 解析为相机后端 `static`；Pi4 权重落入 `engine/flowhmr/ckpts/pi4/` 后自动解析为 `pi4`。影响与取舍见 [ADR 0004](./docs/adr/0004-camera-backend-resolution.md)。

### 5. 一键验收与测试

```bash
./scripts/acceptance.sh
```

脚本依次执行：环境与构建检查、fixtures 与三套单元测试（`pytest`、`cargo test`、`pnpm test`）、随机空闲端口启动 Rust 外壳与真实 Worker、真实 Shell 与 Worker Playwright 闭环（上传 `example.mp4`、五个 Stage 进度、three.js 预览、下载 `example_flowhmr.glb`）、Run 产物与日志校验、GLB 结构检查、Khronos glTF-Validator、Blender 5.3 无头回读（52 骨骼 / 6890 顶点 / 蒙皮 / `motion` / 逐帧误差 < 1e-5 m）与无头渲染截图，最后清理进程并在 `output/acceptance/` 写出 `summary.md`、`summary.json`、`example_flowhmr.glb`、截图与全部日志。失败时脚本以非零退出码结束并清理子进程。

常用单项命令：

```bash
.venv/bin/python -m pytest tests/ -q
(cd server && cargo test)
(cd web && pnpm test)
(cd web && pnpm test:e2e)        # 假 API，需要 8787 与 5173 空闲
python3 docs/spec/fixtures/validate.py
```

真实 Shell 与 Worker Playwright 用例单独运行时需先启动 Shell，再执行：

```bash
cd web
MOCAP_E2E_BASE_URL=http://127.0.0.1:8787 \
MOCAP_ACCEPTANCE_DIR="$PWD/../output/acceptance" \
  pnpm test:e2e:real
```

### 开发模式

```bash
# 终端 1：Shell 与真实 Worker（MOCAP_BIND 默认 127.0.0.1:8787）
MOCAP_ENGINE_ROOT="$PWD/engine/flowhmr" \
MOCAP_WORKER_PYTHON="$PWD/engine/.venv/bin/python" \
MOCAP_OUTPUT_DIR="$PWD/output" \
MOCAP_BIND=127.0.0.1:8787 \
./server/target/debug/mocap-server

# 终端 2：Vite 开发服务器，/api 代理到 Shell
cd web
MOCAP_API_PROXY_TARGET=http://127.0.0.1:8787 pnpm dev
```

打开 `http://127.0.0.1:5173`。生产形态由 Shell 直接托管 `web/dist`，无需 Vite。

## 目录结构

```text
mocap_studio/
├── FlowHMR/                 只读上游子模块（固定 269e76ca，禁止修改）
├── engine/                  gitignored；provision 生成的推理运行时与权重
├── output/                  gitignored；Run 产物、SQLite、日志与 output/acceptance/
├── worker/                  Python Worker、协议、Engine 适配与 worker/glb 导出器
├── server/                  Rust 外壳（axum API、SQLite、队列与 Worker 监督）
├── web/                     React 前端（src/、e2e/ 假 API 与真实服务用例）
├── scripts/                 provision.py、smoke.py、acceptance.sh 与验收检查工具
├── tests/                   Python 单测、GLB 读取/LBS 参考、Khronos 校验封装
├── docs/                    契约 spec/、决策 adr/、协作 agents/、setup.md 与规范
├── GLOSSARY.md              领域术语与代码标识符
├── NOTICE.md                模型来源与第三方许可声明
└── LICENSE                  原创代码 MIT 许可
```

模块说明见 [`worker/README.md`](./worker/README.md)、[`server/README.md`](./server/README.md)、[`web/README.md`](./web/README.md) 与 [`worker/glb/README.md`](./worker/glb/README.md)。

## 常见问题

### 首次启动等待与模型加载

Shell 启动后 Worker 加载 FlowHMR、SAM-3D-Body、YOLO26m 与 SMPL-H，期间 `worker.state = "starting"`，页面显示“推理服务尚未就绪”并禁用上传。本机实测加载约 11 秒、峰值显存约 10 GiB；契约等待上限为 300 秒。加载失败时 `last_error.code = "engine_load_failed"`，Shell 保留同一 Worker 进程并按退避重试 `load`，原因写入 `output/worker.log` 与 `output/shell.log`。

### 上传返回 worker_unavailable

`POST /api/runs` 在 Worker 非 `ready` 时返回 `503 worker_unavailable`，不读取请求体。先检查 `GET /api/health` 的 `worker.state`、`worker.last_error` 与 `MOCAP_WORKER_PYTHON`、`MOCAP_ENGINE_ROOT` 是否指向有效路径；缺失配置时错误码为 `worker_config_missing`。

### Pi4 权重与相机后端

Worker 在 `load` 时按冻结契约 §1.3 解析：`engine/flowhmr/ckpts/pi4/model.safetensors` 与 `third_party/pi4_camera/` 就绪则为 `pi4`，否则 `pycolmap` 可导入则为 `simplevo`，否则为 `static`。本机无 `pycolmap` 且 Pi4 权重未落位，Run 的 `camera_backend` 为 `static`；地图草案提及的 `vggt` 分支不在 v1 冻结解析链内（见 [ADR 0004](./docs/adr/0004-camera-backend-resolution.md)）。需要 Pi4 时执行 `python scripts/provision.py --only pi4-weight --download-pi4`，权重落入 `ckpts/pi4/` 后重启 Shell。

### 显存不足与推理失败

本机 v1 固定参数（`steps=20`、`max_frames=900`、`sam_chunk_size=16`），无参数面板。显存不足时 Run 以 `error.code = "inference_failed"` 失败，失败信息在 Run 详情“详情/排障”与 `output/runs/<run_id>/log.txt`；本机 M6 与端到端验收峰值约 10,124 MiB，建议显存 ≥ 12 GB。

### 输入视频限制

接受 `.mp4` 与 `.mov`（大小写不敏感），文件大小上限 500 MiB；超过 900 帧的视频按 `max_frames=900` 截断，不拒绝上传；多人视频自动选择最长/最大轨迹，不提供手动选人。

### Run 日志与产物位置

`output/shell.log` 记录 Shell 监督与状态迁移，`output/worker.log` 记录 Worker 空闲期输出，`output/runs/<run_id>/log.txt` 记录单次 Run 的完整上游输出与 `[stage]` 进度，`meta.json` 是状态快照，`work/` 保留上游特征缓存（可删除）。`output/acceptance/` 是一次性验收脚本的产物目录，`summary.md` 汇总全部结果与截图路径。

### 端口占用与清理

Shell 默认监听 `127.0.0.1:8787`，用 `MOCAP_BIND` 覆盖；Vite 开发服务器固定 5173；假 API e2e 占用 8787 与 5173，真实服务 e2e 由 `scripts/acceptance.sh` 使用随机空闲端口。终态 Run 在网页删除，或调用 `DELETE /api/runs/<id>`；重建运行时可删除 `engine/`（约 15 GB）后重跑 provision，`~/.cache/uv` 保留依赖缓存。

### 验收中的 Blender 目视确认

`scripts/acceptance.sh` 执行 Blender 5.3 无头回读，逐帧比较 151 帧蒙皮误差并渲染帧 0 / 75 / 150 的 PNG；Blender GUI 中的人工动作、朝向与高度确认由人工完成，属于自动化脚本之外的验收项。

### 许可与商业使用

见下节与 [`NOTICE.md`](./NOTICE.md)。v1 仅限本机个人自用；商业使用或对外分发前必须完成许可评审。

## 许可与模型来源

本仓库原创代码按 MIT 许可发布，见 [`LICENSE`](./LICENSE)。第三方模型与工具的完整清单见 [`NOTICE.md`](./NOTICE.md)：

- FlowHMR 代码为 Apache-2.0，FlowHMR 权重仅限非商业用途；
- SAM-3D-Body 遵循 Meta SAM License；
- SMPL-H / MANO 为非商业许可且禁止再分发，GLB 内嵌其网格与蒙皮权重；
- Pi4 为 CC-BY-NC-4.0（可选，本机未落位）；
- YOLO26m 与 ultralytics 为 **AGPL-3.0**；
- v1 仅限本机个人自用，不对外分发模型权重、GLB 产物或提供网络服务；商业使用或对外分发前必须取得授权或替换受限制组件。

## 相关文档

- [文档索引](./docs/README.md)
- [v1 接口契约](./docs/spec/v1-contracts.md)
- [推理运行时准备](./docs/setup.md)
- [架构决策记录](./docs/adr/README.md)
- [术语表](./GLOSSARY.md)
- [GLB 导出器](./worker/glb/README.md)
- [AI 协作约定](./docs/agents/README.md)
- [文档写作规范](./docs/doc-writing.md)、[文档结构规范](./docs/doc-structure.md)、[注释规范](./docs/comment-convention.md)、[提交信息规范](./docs/git-commit-convention.md)
