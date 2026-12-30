# worker — Python 推理 Worker

常驻 Python 进程：启动时通过 stdio JSON-lines 协议接收 Shell 命令，按需装载一次
FlowHMR Engine，一次处理一个 Run，逐 Stage 上报进度、协作取消，原子写出
`motion.npz` 与 `motion.glb`。协议与产物契约以
[`docs/spec/v1-contracts.md`](../docs/spec/v1-contracts.md) 为准（§1、§5、§6、§7、§9、§10）。

## 启动命令

Shell 按契约 §1.4 拉起 Worker：

```text
cwd  = 仓库根目录
argv = [$MOCAP_WORKER_PYTHON, "-m", "worker.main"]
env  = 继承 + MOCAP_ENGINE_ROOT + MOCAP_OUTPUT_DIR
```

本机示例：

```bash
MOCAP_WORKER_PYTHON=engine/.venv/bin/python
MOCAP_ENGINE_ROOT=$(pwd)/engine/flowhmr
MOCAP_OUTPUT_DIR=$(pwd)/output

cd <repo>
MOCAP_ENGINE_ROOT="$MOCAP_ENGINE_ROOT" MOCAP_OUTPUT_DIR="$MOCAP_OUTPUT_DIR" \
  "$MOCAP_WORKER_PYTHON" -m worker.main
```

模型装载由 `load` 命令触发，启动后 Worker 不主动输出任何内容。模型加载耗时约
1–3 分钟、显存峰值约 9–12 GiB，装载期间 `ready` 等待超时按 Shell 的 300 s 控制。

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `MOCAP_ENGINE_ROOT` | 无（必需） | `engine/flowhmr` 绝对路径，必须包含 `ckpts/`、`checkpoints/flowhmr_latest/`、`assets/body_models/` |
| `MOCAP_OUTPUT_DIR` | `<repo>/output` | Run 目录、`worker.log` 的根目录。Worker 在 `run` 中校验 `output_dir = <MOCAP_OUTPUT_DIR>/runs/<run_id>` |

`MOCAP_WORKER_PYTHON` 由 Shell 使用，Worker 本身不读取该变量。Worker 启动时把
`MOCAP_ENGINE_ROOT` 加入 `sys.path` 并切换到该目录，以适配上游按包根相对路径解析
`assets/...`、`ckpts/...` 的约定；所有协议与产物路径均使用绝对路径。

## 协议版本

- `protocol_version = 1`（与契约 §6 一致）；`worker_version` 取 `worker/__init__.py` 的
  semver 字符串，当前为 `0.1.0`。
- 命令：`load`、`run`、`cancel`、`shutdown`、`ping`；事件：`ready`、`stage`、`done`、
  `error`、`pong`。所有消息均为单行 UTF-8 JSON，`protocol_version != 1` 时回
  `error{unsupported_protocol_version, fatal:true}` 并以退出码 1 退出。
- stdout 只承载协议 JSON-lines：Worker 在启动时复制原始 fd 1 作为协议写端，把 fd 1
  与 fd 2 重定向到日志文件。第三方 `print()` 与 stderr 不进入协议流。
- Stage 固定为 `detection`、`camera`、`feature_extract`、`generation`、`glb_export`；
  上游的 `preprocess` / `sam_extract` 回调被吞掉，`glb_export` 由 Worker 在
  `generation` 完成后合成。每个 Stage 的首事件为 `running@0`、末事件为
  `completed@100`，进度单调不减且按固定顺序串行。
- 固定参数见契约 §1.2，`run.params` 的键集合、类型与值必须完全匹配，否则回
  `error{invalid_params}`。`person_selection = "auto"` 对应
  `process_video(..., person_selector=None)`。

## 相机后端解析条件

Worker 在每次 `load` 时执行一次解析，结果写入 `ready.engine.camera_backend`：

1. `pi4`：`<MOCAP_ENGINE_ROOT>/ckpts/pi4/model.safetensors` 是大小大于 0 的常规文件，
   且 `<MOCAP_ENGINE_ROOT>/third_party/pi4_camera/` 下同时存在 `encoder.py`、
   `decoder.py`、`layers.py`、`heads/camera.py`、`heads/metric.py`。
2. `simplevo`：上述 Pi4 条件不满足，且 Worker 所在 Python 环境执行 `import pycolmap`
   成功。
3. `static`：其余情况。

解析结果不参与 `run.params`（`camera` 恒为 `"auto"`）；`run` 时以该后端调用
`process_video(..., camera_backend=<resolved>, static_camera=<resolved == "static">)`。
本机当前无 Pi4 权重且 Engine 环境无 `pycolmap`，因此解析为 `static`。

## Engine 装载与产物

- 装载前检查 `checkpoints/flowhmr_latest/flowhmr_latest.ckpt`、`config.yml`、
  `ckpts/yolo26m/yolo26m.pt`、SAM-3D-Body 的 `model.ckpt` 与 `assets/mhr_model.pt`、
  `assets/body_models/smplh/neutral/model.npz`、`smpl_neutral_J_regressor.pt`、
  `assets/motion_stats.json` 与 `third_party/sam-3d-body/`；缺失时回
  `error{engine_load_failed}`，消息列出缺失项；该错误非致命，Worker 回到空闲态并允许
  Shell 再次发送 `load` 重试。
- 调用上游 `V2MInferenceEngine.build(ckpt=..., model_cfg_path=..., device="cuda" 或
  "cpu", validation_steps=20, postprocess=False, detector_backend="yolo26m")`。
- 每次 Run 调用前设置 `pipeline.validation_steps = 20`，并调用
  `process_video(video_path, <output_dir>/work, seed=0, cfg_scale=1.0, max_frames=900,
  static_camera=..., camera_backend=..., detector_backend="yolo26m",
  person_selector=None, progress_callback=..., cancel_check=..., sam_chunk_size=16)`。
- 上游在 `<output_dir>/work/input/input_seed0_origin.npz` 写出动作；Worker 通过同目录
  `motion.npz.tmp` + `fsync` + `os.replace` 原子生成 `<output_dir>/motion.npz`，再调用
  `worker.glb.export_npz_to_glb` 以原子写生成 `<output_dir>/motion.glb`。`work/` 目录
  保留供排障与缓存复用，可由用户按需删除。
- 失败时 `done{status:"failed"}` 的 `error.code`：上游推理异常映射为
  `inference_failed`，视频打开/解码失败映射为 `invalid_input`，生成 npz 缺失映射为
  `motion_missing`，GLB 导出器的 `GlbExportError.code` 原样透传，产物写入失败映射为
  `write_failed`，其余内部异常映射为 `internal_error`。

## 日志与调试

- 空闲期 stdout/stderr 写入 `<MOCAP_OUTPUT_DIR>/worker.log`；Run 期间 fd 1/fd 2 切到
  `<output_dir>/log.txt`（追加），包含上游 `print`/stderr、每行 `[stage] ...` 进度、
  起止 banner 与失败时的完整 traceback，Run 结束后切回 `worker.log`。
- Worker 未捕获异常会把 traceback 同时写入日志与原始 stderr，以非 0 退出码结束；
  协议级不可恢复错误发 `error{fatal:true}` 后退出。
- 手工调试协议时可从仓库根目录启动 Worker，向 stdin 逐行发送 JSON，并检查 stdout：
  每一行都必须是协议 JSON。快速无 GPU 调试可使用 fake engine 入口
  `python -m tests.fake_worker`（由环境变量控制行为，见 `tests/fake_worker.py`）。
- 排查 `engine_load_failed`：核对 `MOCAP_ENGINE_ROOT` 与 §1.4 的必需文件，或查看
  `worker.log` 中 `EngineLoadError` 之前的 traceback。排查 Run 失败：查看对应
  `<output_dir>/log.txt` 的 traceback 与 `done.error.code`。
- 相机后端与设备记录在 `ready.engine`；如需确认本机解析条件，可运行：

```bash
.venv/bin/python -c "from worker.engine import resolve_camera_backend; print(resolve_camera_backend('engine/flowhmr'))"
```

## 测试

```bash
# 默认套件：不含 slow，无需 torch/GPU（协议测试使用 fake engine 与合成 body model）
.venv/bin/python -m pytest tests/ -q

# 真实 Engine 集成测试（slow；需要已 provision 的 engine/ 与 GPU）
.venv/bin/python -m pytest tests/test_worker_integration.py -q -m slow
```

真实集成测试用 `engine/.venv/bin/python -m worker.main` 跑
`engine/flowhmr/assets/example/example.mp4`，断言 151 帧 npz、有效 GLB 与完整事件流；
`pytest.ini` 默认排除 `slow` 标记，环境不具备时测试自动 skip。
