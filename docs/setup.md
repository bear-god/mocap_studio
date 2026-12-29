# 环境搭建：`engine/` 推理运行时

本文说明如何在本机（Arch / RTX 4090 24 GB）把 FlowHMR 的 V2M 推理链路准备成可用状态。
全部产物落在 `engine/`，该目录被根 `.gitignore` 排除，不进版本库。

> 本机实测（2026-12-06）：`provision.py` 全流程 **4.5 分钟**、占盘 **11 GB**、六个冒烟里程碑全过。
> 其中 Python 环境命中 `~/.cache/uv` 只花 2.1 秒，4.83 GB 权重下载 254.8 秒。

## 快速开始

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

不装 Pi4 也能验收：`--static_camera`（固定机位）或后续改用 `--camera vggt`。

## 为什么要有 `engine/`

- `FlowHMR/` 是上游 `flowhmr/flowhmr` 的 git submodule（固定 `269e76ca`），只读；不往里写权重或手动修改子模块。
- 上游代码按**包根相对路径**解析资源（`ckpts/`、`checkpoints/`、`assets/body_models/`、`third_party/pi4_camera/`，见 `flowhmr/utils/runtime_camera_backends.py:124`、`runtime_sam_features.py:15`），所以运行时必须是**完整副本**，不能用 symlink 拼子目录。
- worker（工单 08）通过 `MOCAP_ENGINE_ROOT=engine/flowhmr` 指向它，用 `engine/.venv/bin/python` 启动。

## 目录布局

```
engine/
├── .venv/                  Python 3.11.18 + torch 2.5.1+cu118 + ultralytics 8.4.216
├── .downloads/             慢/可选资产的暂存区（Pi4、SMPL-H 原件），可随时删除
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
| GPU | 显存 ≥ 12 GB（M6 峰值 10,125 MiB） | RTX 4090 24 GB ✅ |
| Python | 由 `uv` 托管 3.11（无需系统 3.11） | 3.11.18 ✅ |
| 磁盘 | ≥ 12 GB（venv 6.2 GB + 运行时 4.5 GB） | 2.2 T 可用 ✅ |
| 网络 | ModelScope 直连、GitHub API、HF 走代理 | ✅ |

## 步骤与幂等性

`scripts/provision.py` 的每一步都先查状态，因此可以反复执行：

| 步骤 | 做什么 | 幂等判据 | 实测 |
|---|---|---|---|
| `source` | 复制 `FlowHMR/`（submodule）→ `engine/flowhmr/`，排除 `.git`、权重目录、已生成的子模块 | 每次覆盖同名文件，**从不删除**权重 | 227 文件 / 0.0 s |
| `submodules` | 优先校验已初始化的 `FlowHMR/third_party/sam-3d-body`，否则用本机 `FlowHMR-Windows` 的检出，校验 HEAD 与工作区后复制 | HEAD 必须等于 `b5c765a0` | 105 文件 |
| `pi4-code` | 跑上游 `tools/setup_pi4_camera.py`（13 次 `api.github.com`） | `third_party/pi4_camera/REVISION` 匹配 | 14 文件 |
| `venv` | `uv venv --python 3.11`，先试 `--offline`，失败再走阿里云 | 已存在的 venv 直接复用 | **2.1 s**（全命中 uv 缓存） |
| `weights` | 下载 + 校验 8 个权重（见下表） | 每个文件先比对大小与 sha256 | **254.8 s** |
| `pi4-weight` | 可选；从 `.downloads/pi4/` 落位或分块下载 | 同上 | 未完成（见下） |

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

除 YOLO26m（上游未发布 LFS 摘要）外，每个文件都按 pinned sha256 校验，值与
[`research/env-provisioning.md`](../.scratch/video-to-glb-v1/research/env-provisioning.md) §3 一致。

## 冒烟记录（本机实测 2026-12-06）

| 里程碑 | 内容 | 耗时 | 峰值显存 | 结果 |
|---|---|---:|---:|---|
| M0 | torch 2.5.1+cu118 / CUDA 可用 / RTX 4090 | 1.5 s | 24 MiB | PASS |
| M1 | `check_files()` 权重齐全 | 1.1 s | 21 MiB | PASS |
| M2 | SMPL-H 加载，52 关节 | 1.0 s | 21 MiB | PASS |
| M3 | SAM3D 加载（bf16） | 15.1 s | 3,973 MiB | PASS |
| M4 | YOLO26m 检测 `example.mp4` | 3.5 s | 753 MiB | PASS |
| M5 | `third_party.pi4_camera` 可导入 | 1.0 s | 21 MiB | PASS |
| M6 | **端到端** `--static_camera` | 34.0 s | **10,125 MiB** | PASS |

M6 细节：151 帧、检测出 2 条轨迹、自动选最长（151 帧）；模型加载 13.7 s、SAM 特征 15.8 s、生成 18.8 s；
产物 `engine/flowhmr/output/example/flowhmr_latest.npz`（`poses (151,52,3)`、`trans (151,3)`，float32）。

M6 输出目录里还有 `example_30fps.mp4`、`example_bbox.npz`、`example_static_camera.npz`、
`example_sam3d_feat_static.pt` —— 这些是特征缓存，同参数重跑会复用。

## 已知坑

1. **国际线路单连接只有 6–10 KB/s**。所以 SMPL-H 与 Pi4 必须走 `scripts/fetch_parallel.sh` 分块并行；SMPL-H 的已校验副本在 `engine/.downloads/smplh/`，重装时直接复用。
2. **Pi4 权重很慢且没有国内镜像**。实测 64 路并行约 100–180 KB/s（比研究时的 429 KB/s 更差），1.86 GB 需要 2–6 小时。它不在默认冒烟路径上，可以后台跑。
3. **`torch.hub` 会联网探测 dinov3 分支**。本机 `~/.cache/torch/hub/facebookresearch_dinov3_main` 已存在，M3 直接命中缓存；换机器需要预置该缓存或装 `sitecustomize.py` 补丁。
4. **`pytorch-lightning` 会把 torch 换成 CPU 版**。`provision.py` 用 constraints 钉住 `torch==2.5.1+cu118` / `numpy<2`，M0 会验证 `cuda True`。
5. **Pi4 的代码与权重是两条独立通道**：代码走 `api.github.com`（`setup_pi4_camera.py`），权重走 HF。只有两者都到位 `--camera pi4` 才可用。
6. **`--camera vggt` 在 24 GB 上必须 `--camera_interval 10+`**（上游 A100 实测 interval=1 峰值 31.69 GiB）。
7. **真实 SMPL-H 的蒙皮权重单个顶点最多 8 个非零影响**，而 GLB 导出器目前按 top-4 裁剪、并在丢失质量 > 1e-3 时拒绝导出 —— 真实模型在顶点 1998 丢失 6.4e-3，所以现在用真实权重导出会直接报 `skin_weights_invalid`。这是工单 06 的遗留问题（当初只用合成体模测过），已登记为工单 12；绕过验证时可在运行时把 `DROPPED_WEIGHT_TOLERANCE` 临时调大，产物能过 Blender 回读，但会带 63 条 validator 警告。

## 常见问题

**`missing files (see docs/install.md)`**
权重没下全。跑 `python scripts/provision.py --check` 看哪一项缺失，再 `--only weights`。

**`cuda False` / torch 变成 CPU 版**
`pytorch-lightning` 覆盖了 torch。重跑 `python scripts/provision.py --only venv`（会用 constraints 重装）。

**OOM**
按顺序降：`--sam_chunk_size 16 → 8 → 4`；动态相机加 `--camera_interval 10`；或 `--static_camera`。

**想重来一次**
删 `engine/` 即可（11 GB），但 `~/.cache/uv` 别清 —— 那是 2 秒装完依赖的原因。

## 许可提醒

FlowHMR 权重、SMPL-H、Pi4 均为**非商业**许可，YOLO26 为 **AGPL-3.0**。
v1 仅本机自用，不对外分发或提供网络服务；商业使用需另行取得授权或替换组件。
