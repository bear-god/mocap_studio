# 推理运行时准备

本页记录本机（Arch / RTX 4090 24 GB）FlowHMR V2M 推理链路的准备流程。全部产物落在 `engine/`，该目录被根 `.gitignore` 排除，不进入版本库。

2026-12-06 本机实测：`provision.py` 全流程 4.5 分钟、占盘 11 GB、六个冒烟里程碑全部通过；Python 环境命中 `~/.cache/uv` 用时 2.1 秒，4.83 GB 权重下载用时 254.8 秒。

运行时准备完成后，按[根 README 快速开始](../README.md#快速开始)构建并启动 Rust 外壳与前端；一条命令验收见 [`scripts/acceptance.sh`](../scripts/acceptance.sh)。

## 准备流程

```bash
# 0. 克隆后初始化只读基线 submodule（只拉 FlowHMR 本体）
git submodule update --init FlowHMR

# 1. 准备运行时（幂等，可反复执行；中断后重跑即可续上）
python scripts/provision.py

# 2. 冒烟：M0 环境 → M1 权重 → M2 SMPL-H → M3 SAM3D → M4 YOLO → M5 Pi4 代码 → M6 端到端
python scripts/smoke.py

# 只跑某几步 / 只看状态
python scripts/provision.py --only venv
python scripts/provision.py --check
```

可选：Pi4 相机权重（1.86 GB，只有 HF 源，当前线路 100–180 KB/s，约 2–6 小时）：

```bash
python scripts/provision.py --only pi4-weight --download-pi4
```

Pi4 权重未落位时，Worker 按[接口契约 §1.3](./spec/v1-contracts.md#13-相机后端解析worker-在-load-时执行一次)解析相机后端：Pi4 权重与代码就绪为 `pi4`，否则 `pycolmap` 可导入为 `simplevo`，否则为 `static`（固定机位）。`vggt` 保留在契约枚举中，不进入 v1 自动解析链，详见 [ADR 0004](./adr/0004-camera-backend-resolution.md)。

## 运行时副本

- `FlowHMR/` 是上游 `flowhmr/flowhmr` 的 git submodule（固定 `269e76ca`），只读；禁止写入权重或修改子模块。
- 上游代码按**包根相对路径**解析资源（`ckpts/`、`checkpoints/`、`assets/body_models/`、`third_party/pi4_camera/`，见 `flowhmr/utils/runtime_camera_backends.py:124`、`runtime_sam_features.py:15`），因此运行时必须是**完整副本**，禁止用 symlink 拼接子目录。
- Worker 通过 `MOCAP_ENGINE_ROOT=engine/flowhmr` 指向它；Shell 通过 `MOCAP_WORKER_PYTHON` 使用 `engine/.venv/bin/python` 启动 Worker。

## Shell 与 Worker 环境变量

Shell 与 Worker 的启动契约以[接口契约 §1.4](./spec/v1-contracts.md#14-共享环境变量) 为准；本机常用取值如下：

| 变量 | 本机取值 | 使用方 | 说明 |
|---|---|---|---|
| `MOCAP_ENGINE_ROOT` | `$(pwd)/engine/flowhmr` | Worker | 上游包根副本，必须包含权重与 `third_party/` |
| `MOCAP_WORKER_PYTHON` | `$(pwd)/engine/.venv/bin/python` | Shell | Shell 拉起 Worker 的 Python 解释器 |
| `MOCAP_OUTPUT_DIR` | `$(pwd)/output` | Shell + Worker | Run 目录、SQLite、日志与验收产物根 |
| `MOCAP_DB_PATH` | `<MOCAP_OUTPUT_DIR>/mocap.db` | Shell | SQLite 文件 |
| `MOCAP_BIND` | `127.0.0.1:8787` | Shell | HTTP 监听地址，默认仅监听回环地址 |
| `MOCAP_WEB_DIST` | `$(pwd)/web/dist` | Shell | 前端构建产物；缺失时 API 仍可用但不提供页面 |
| `MOCAP_REPO_ROOT` | 自动解析 | Shell | 可选覆盖；测试用临时目录时指定 |

启动命令见[根 README 快速开始](../README.md#快速开始)。`MOCAP_WORKER_PYTHON` 或 `MOCAP_ENGINE_ROOT` 缺失时，Shell 启动成功但 `worker.state = "unavailable"`、`worker.last_error.code = "worker_config_missing"`，上传返回 `503 worker_unavailable`。

## 目录布局

```
engine/
├── .venv/                  Python 3.11.18 + torch 2.5.1+cu118 + ultralytics 8.4.216
├── .downloads/             慢/可选资产的暂存区（Pi4、SMPL-H 原件），随时删除
└── flowhmr/                运行时包根 —— 上游源码副本 + 资源
    ├── run_v2m_demo_generation.py
    ├── ckpts/
    │   ├── sam-3d-body-dinov3/   model.ckpt / model_config.yaml / assets/mhr_model.pt
    │   ├── yolo26m/              yolo26m.pt
    │   └── pi4/                  model.safetensors（可选）
    ├── checkpoints/flowhmr_latest/  flowhmr_latest.ckpt + config.yml
    ├── assets/body_models/       smplh/neutral/model.npz + smpl_neutral_J_regressor.pt
    └── third_party/
        ├── sam-3d-body/          从 FlowHMR-Windows 复制（pinned b5c765a0）
        └── pi4_camera/           setup_pi4_camera.py 生成（13 文件 + REVISION）
```

## 前置条件

| 项 | 要求 | 本机现状 |
|---|---|---|
| GPU | 显存 ≥ 12 GB（M6 峰值 10,125 MiB） | RTX 4090 24 GB，满足 |
| Python | 由 `uv` 托管 3.11（无需系统 3.11） | 3.11.18，满足 |
| 磁盘 | ≥ 12 GB（venv 6.2 GB + 运行时 4.5 GB） | 2.2 T 可用，满足 |
| 网络 | ModelScope 直连、GitHub API、HF 走代理 | 满足 |

## 步骤与幂等性

`scripts/provision.py` 的每一步都先查状态，因此允许反复执行：

| 步骤 | 做什么 | 幂等判据 | 实测 |
|---|---|---|---|
| `source` | 复制 `FlowHMR/`（submodule）→ `engine/flowhmr/`，排除 `.git`、权重目录、已生成的子模块 | 每次覆盖同名文件，**从不删除**权重 | 227 文件 / 0.0 s |
| `submodules` | 优先校验已初始化的 `FlowHMR/third_party/sam-3d-body`，否则用本机 `FlowHMR-Windows` 的检出，校验 HEAD 与工作区后复制 | HEAD 必须等于 `b5c765a0` | 105 文件 |
| `pi4-code` | 运行上游 `tools/setup_pi4_camera.py`（13 次 `api.github.com`） | `third_party/pi4_camera/REVISION` 匹配 | 14 文件 |
| `venv` | `uv venv --python 3.11`，先试 `--offline`，失败再走阿里云 | 已存在的 venv 直接复用 | **2.1 s**（全命中 uv 缓存） |
| `weights` | 下载 + 校验 8 个权重（见下表） | 每个文件先比对大小与 sha256 | **254.8 s** |
| `pi4-weight` | 可选；从 `.downloads/pi4/` 落位或分块下载 | 同上 | 未完成 |

### 权重清单

| 文件 | 字节 | 渠道 | 许可 |
|---|---:|---|---|
| `checkpoints/flowhmr_latest/flowhmr_latest.ckpt` | 1,841,702,021 | ModelScope | 非商业 |
| `checkpoints/flowhmr_latest/config.yml` | 3,067 | ModelScope | 同上 |
| `ckpts/sam-3d-body-dinov3/model.ckpt` | 2,109,129,346 | ModelScope（官方 gated 的字节一致镜像） | SAM License |
| `ckpts/sam-3d-body-dinov3/assets/mhr_model.pt` | 696,110,248 | ModelScope | 同上 |
| `ckpts/sam-3d-body-dinov3/model_config.yaml` | 1,488 | ModelScope | 同上 |
| `ckpts/yolo26m/yolo26m.pt` | 44,255,705 | ModelScope | **AGPL-3.0** |
| `assets/body_models/smplh/neutral/model.npz` | 87,259,106 | HF 社区镜像 `Tevior/smplh` | SMPL-H / MANO，**非商业** |
| `assets/body_models/smpl_neutral_J_regressor.pt` | 662,187 | GitHub raw | GVHMR 仓库许可 |
| `ckpts/pi4/model.safetensors`（可选） | 1,995,767,812 | 仅 HF `yyfz233/Pi4` | **CC-BY-NC-4.0** |

除 YOLO26m（上游未发布 LFS 摘要，按大小与加载检查）外，每个文件按 `scripts/provision.py` 中的 pinned sha256 清单校验。

## 冒烟记录

2026-12-06 本机实测：

| 里程碑 | 内容 | 耗时 | 峰值显存 | 结果 |
|---|---|---:|---:|---|
| M0 | torch 2.5.1+cu118 / CUDA 可用 / RTX 4090 | 1.5 s | 24 MiB | 通过 |
| M1 | `check_files()` 权重齐全 | 1.1 s | 21 MiB | 通过 |
| M2 | SMPL-H 加载，52 关节 | 1.0 s | 21 MiB | 通过 |
| M3 | SAM3D 加载（bf16） | 15.1 s | 3,973 MiB | 通过 |
| M4 | YOLO26m 检测 `example.mp4` | 3.5 s | 753 MiB | 通过 |
| M5 | `third_party.pi4_camera` 可导入 | 1.0 s | 21 MiB | 通过 |
| M6 | **端到端** `--static_camera` | 34.0 s | **10,125 MiB** | 通过 |

M6 细节：151 帧、检测出 2 条轨迹、自动选最长（151 帧）；模型加载 13.7 s、SAM 特征 15.8 s、生成 18.8 s；产物 `engine/flowhmr/output/example/flowhmr_latest.npz`（`poses (151,52,3)`、`trans (151,3)`，float32）。

M6 输出目录中还有 `example_30fps.mp4`、`example_bbox.npz`、`example_static_camera.npz`、`example_sam3d_feat_static.pt`；这些文件是特征缓存，同参数重跑会复用。

## 已知问题

1. **国际线路单连接只有 6–10 KB/s**。SMPL-H 与 Pi4 必须走 `scripts/fetch_parallel.sh` 分块并行；SMPL-H 的已校验副本在 `engine/.downloads/smplh/`，重装时直接复用。
2. **Pi4 权重下载缓慢且没有国内镜像**。实测 64 路并行约 100–180 KB/s（研究阶段 429 KB/s），1.86 GB 需要 2–6 小时。该步骤不在默认冒烟路径上，可选在后台执行；本机当前只有 `engine/.downloads/pi4/model.safetensors` 暂存文件，未落位到 `engine/flowhmr/ckpts/pi4/`，Worker 解析为 `static`。
3. **`torch.hub` 会联网探测 dinov3 分支**。本机 `~/.cache/torch/hub/facebookresearch_dinov3_main` 已存在，M3 直接命中缓存；换机器需要预置该缓存或安装 `sitecustomize.py` 补丁。
4. **`pytorch-lightning` 会把 torch 换成 CPU 版**。`provision.py` 用 constraints 钉住 `torch==2.5.1+cu118` / `numpy<2`，M0 验证 `cuda True`。
5. **Pi4 的代码与权重是两条独立通道**：代码走 `api.github.com`（`setup_pi4_camera.py`），权重走 HF。两者都到位后 `--camera pi4` 可用。
6. **`--camera vggt` 在 24 GB 上必须 `--camera_interval 10+`**（上游 A100 实测 interval=1 峰值 31.69 GiB）。
7. **真实 SMPL-H 的蒙皮权重单个顶点最多 8 个非零影响**。GLB 导出器保留 top-4 重归一化，丢弃质量上限 `1e-2`（真实模型在顶点 1998 最大丢弃 6.407e-3），零权重 padding 槽位关节号写 0；真实权重导出已通过 validator 0 errors / 0 warnings 与 Blender 回读（见 `docs/adr/0003-glb-skinning-top4.md`）。

## 常见问题

**`missing files (see docs/install.md)`**
权重未下全。运行 `python scripts/provision.py --check` 查看缺失项，再执行 `--only weights`。

**`cuda False` / torch 变为 CPU 版**
`pytorch-lightning` 覆盖了 torch。重跑 `python scripts/provision.py --only venv`（使用 constraints 重装）。

**OOM**
按顺序降低参数：`--sam_chunk_size 16 → 8 → 4`；动态相机加 `--camera_interval 10`；或改用 `--static_camera`。

**重置运行时**
删除 `engine/`（11 GB）；`~/.cache/uv` 保留，用于 2 秒完成依赖安装。

## 许可

本仓库原创代码按 MIT 许可发布（[LICENSE](../LICENSE)），模型与第三方组件的完整清单见 [NOTICE.md](../NOTICE.md)。
FlowHMR 权重、SMPL-H、Pi4 均为**非商业**许可，YOLO26 为 **AGPL-3.0**；v1 仅本机自用，不对外分发模型权重、GLB 产物或提供网络服务；商业使用或对外分发前必须取得授权或替换组件。
