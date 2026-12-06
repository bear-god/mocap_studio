# FlowHMR V2M 推理：环境搭建清单 + 风险登记

> 目的：为「在本机（Arch / RTX 4090 24GB）跑通 FlowHMR 默认 V2M 推理链路」提供可执行的搭建清单、事实核查与风险登记，供架构决策使用。
> 范围：`30fps transcode → YOLO26m 检测跟踪 → Pi4 相机 → SAM 3D Body → flowhmr_latest 生成`，输入 `FlowHMR/assets/example/example.mp4`。
> 不在范围内：FBX 导出、PHC+ 仿真、GRPO 训练、VGGT-Omega 相机、YOLOX 检测器。
>
> **本次调研未执行任何安装或大文件下载**（遵守任务约束）。所有"可下载"结论来自 HTTP API/HEAD/range 实测 + 镜像元数据；"已跑通"结论来自本机 2026-11-23 的端到端记录（见 §2.3）。
>
> 状态图例：✅ 本次实测/已核实 · 📋 上游文档或本地记录 · 🧪 推断（未验证） · ⛔ 当前阻塞

---

## 0. 结论摘要（TL;DR）

1. **V2M 只需要 1 个子模块 + 1 个脚本生成的相机代码**：`third_party/sam-3d-body`（pinned `b5c765a0`）与 `tools/setup_pi4_camera.py` 生成的 `third_party/pi4_camera/`。YOLOX / VGGT-Omega / PerpetualHumanoidControl **完全不需要**（默认检测器走 `ultralytics` YOLO26m，默认相机走 Pi4，PHC 只服务仿真/训练）。
2. **子模块内容不必联网拉取**：本机 `~/projects/FlowHMR-Windows/third_party/` 里的 4 个已检出子模块，其 HEAD **逐一等于**上游 `269e76ca` 的 pinned SHA（sam-3d-body `b5c765a0…`、vggt-omega `48b23c8c…`、YOLOX `6ddff482…`、PHC `846988d4…`），且工作区干净。可直接 rsync 复用。
3. **Python 依赖可零下载复现**：`~/.cache/uv`（6.9 GB）仍完整保留上次验证环境的 **cp311** 轮子（含 `torch-2.5.1+cu118`、`ultralytics-8.4.216`、`pytorch_lightning-2.6.6`、编译好的 `motion_correction` / `rgbmocap_correction`）。**选 Python 3.11 = 缓存命中、无需下载；选 3.10 = 全部重下（仅 torch 就 ~2.4 GB）**。
4. **网络是本次唯一硬约束**：今天实测国际线路 ≈ 0.6–8 KB/s（PyTorch 官方源 6 KB/s、hf-mirror 7.6 KB/s、codeload 7.8 KB/s），而 **ModelScope ≈ 11–14 MB/s、阿里云 PyPI/PyTorch-wheels 均 200 OK**。因此：**SAM3D / FlowHMR / YOLO26m 全部改走 ModelScope**（三者的 sha256/etag 与上游 pinned 值逐字节一致，已核实）；**Pi4（1.86 GB）与 SMPL-H（87 MB）没有 ModelScope 镜像，当前被带宽阻塞**。
5. **因此推荐两段式目标**：先以 `--static_camera`（或 `--camera simplevo`）跑通端到端（不依赖 Pi4 权重），再单独解决 Pi4 权重渠道；`--static_camera` 是上游文档明确支持的模式，产物仍是标准 `.npz`。
6. 许可方面有 4 个非商业/强 copyleft 约束（FlowHMR 权重、SMPL-H、Pi4 CC-BY-NC-4.0、YOLO26 AGPL-3.0），商业使用需单独授权，见 §5。

---

## 1. 事实基线

### 1.1 仓库与上游快照

| 项 | 值 | 证据 |
|---|---|---|
| 本仓库 | `/home/beargod/projects/mocap_studio`（git 根，工作区干净） | `git status --porcelain` 输出 0 行 |
| vendored 快照 | `FlowHMR/`，无 `.git`，跟踪 **228** 个文件 | `git ls-files FlowHMR \| wc -l` = 228 |
| 上游 commit | `269e76ca` → 完整 SHA **`269e76caad020bd0c02ac6f4eec82ea7a5f3f985`**，tree `e67c6f1a874d45da09f48b6a4fe3bc09712375e6` | GitHub API `commits/269e76ca`（作者日期 2026-11-25） |
| 上游 pin 的子模块 | 见 §1.2 | GitHub API `git/trees/f702ddff…`（third_party 子树） |
| 本机 GPU | RTX 4090 24 GB（24564 MiB，compute cap 8.9），驱动 620.73.04 / CUDA UMD 13.5 | `nvidia-smi --query-gpu=…` |
| 系统 | no conda；python 3.12/3.14（系统）；uv 0.13.12；gcc 16.2.1；cmake 4.5.1；ffmpeg n9.1；git 2.56.1 + git-lfs 3.8.1；24 核 / 62 GB 内存；`/` 2.2 T 可用 | 逐项 `--version` 实测 |

### 1.2 子模块 pinned SHA 对照（本次实测）

上游 `269e76ca` 的 `third_party/` 树（mode 160000 = gitlink）与本地 `~/projects/FlowHMR-Windows` 已检出 HEAD 的对照：

| 子模块 | 上游 pinned SHA | FlowHMR-Windows HEAD | 一致 | V2M 默认链路需要？ |
|---|---|---|---|---|
| `third_party/sam-3d-body` | `b5c765a0d89d789985e186d396315e7590887b94` | 同 | ✅ | **必需** |
| `third_party/vggt-omega` | `48b23c8ce72c9a8fcf987f0d7f43d8e4870759f6` | 同 | ✅ | 不需要（仅 `--camera vggt`） |
| `third_party/YOLOX` | `6ddff4824372906469a7fae2dc3206c7aa4bbaee` | 同 | ✅ | 不需要（默认 ultralytics） |
| `third_party/PerpetualHumanoidControl` | `846988d433ce1f341e85ac6fbd2cd51911bb3341` | 同 | ✅ | 不需要（PHC+ 仿真/GRPO） |
| `third_party/pi4_camera` | **不是子模块**：由 `tools/setup_pi4_camera.py` 从 GitHub API 拉 13 个文件 @ `yyfz/Pi4@32dfbea9ce6268ea17446208a804710df9475c32` | 未生成 | — | **默认相机需要**；可用 `--static_camera` / `--camera simplevo` 绕开 |

> 注：`pi4_camera` 的 13 个文件是纯 PyTorch 子集（`encoder.py`/`decoder.py`/`layers.py`/`heads/{camera,metric}.py` + 8 个 license），运行后在目录内写 `REVISION` 文件。修订号 `32dfbea9…` 实测存在（2026-11-18），`contents/pi4/models/encoder.py?ref=…` 返回 200。
>
> FlowHMR-Windows 四个子模块工作区 `git status --porcelain` 均为 0 行、`.git` 存在、`HEAD` 为 detached（`## HEAD (no branch)`），可直接作为干净副本使用。

### 1.3 默认 V2M 链路的真实依赖（按代码核实，而非仅按文档）

`docs/install.md` 的 Setup 表明确 V2M = 步骤 1、2、4.1（仅 SMPL-H）、4.3、5.1–5.2，即**不需要**安装步骤 3（Isaac Gym/PHC）和 4.2（PHC 权重）。逐项代码证据：

| 环节 | 实现位置 | 依赖 | 结论 |
|---|---|---|---|
| 检测/跟踪 | `flowhmr/utils/runtime_video_processing.py:137 UltralyticsHumanDetector`（`from ultralytics import YOLO`，`imgsz=640`，`classes=[0]`） | `ultralytics` + `ckpts/yolo26m/yolo26m.pt` | 用 pip 包，**不用 YOLOX 子模块** |
| 相机 | `flowhmr/utils/runtime_camera_backends.py:117` `from third_party.pi4_camera.encoder import Encoder` … | 脚本生成的 `third_party/pi4_camera/` + `ckpts/pi4/model.safetensors` | 默认 `pi4` |
| 人体特征 | `flowhmr/utils/runtime_sam_features.py:15-21` 把 `third_party/sam-3d-body` 插入 `sys.path`，`from sam_3d_body import SAM3DBodyEstimator, load_sam_3d_body` | 子模块代码 + `ckpts/sam-3d-body-dinov3/{model.ckpt,model_config.yaml,assets/mhr_model.pt}` | **唯一必需子模块** |
| 生成 | `flowhmr/pipeline/v2m_inference.py` `build_pipeline(...)` | `checkpoints/flowhmr_latest/{ckpt,config.yml}` + SMPL-H | 必需 |
| 身体模型 | `flowhmr/core/bodymodels/smpl_skeleton.py` | `assets/body_models/smplh/neutral/model.npz` + `smpl_neutral_J_regressor.pt` | 必需 |
| 可选后处理 | `flowhmr/utils/runtime_v2m_postprocess_simple.py`（懒加载） | `third_party/{KimodoMotionCorrection,RGBMocapCorrection}` 编译 | 可选（默认关） |
| 可选 FBX | `flowhmr/core/export/smplh2fbx.py`（懒加载） | `fbxsdkpy==2020.1.post2`（仅 py3.10 轮子） | 不需要 |
| 启动校验 | `run_v2m_demo_generation.py: check_files()` 与 `tools/web/server.py: REQUIRED_FILES` | 仅校验 sam-3d-body 三件 + SMPL 两件 + ckpt + 检测器/相机权重 | 与上表一致 |

`tools/web/server.py:78 load_engine()` 只做 `V2MInferenceEngine.build()`；`build()`（`v2m_inference.py:494`）**启动时一次性加载**：VideoProcessor（YOLO）→ SAM3D extractor → FlowHMR pipeline → `SMPLSkeleton`+`SMPLMesh`。VGGT 首次动态相机任务才加载（`load_engine` docstring 明说），postprocess 首次使用时构建。**这与显存估算直接相关（见 §9.2）。**

### 1.4 缺失清单（`FlowHMR/` 内，按上游预期路径）

| # | 路径 | 类型 | 大小（字节，实测元数据） | 来源 | 当前状态 |
|--:|---|---|---:|---|---|
| 1 | `third_party/sam-3d-body/` | 代码 | 105 个跟踪文件，24 MB（含 .git） | 本地 `FlowHMR-Windows` 副本（SHA 相同）或 jsDelivr | **可离线复制** ✅ |
| 2 | `third_party/pi4_camera/` | 代码 | 13 文件，< 1 MB | `python tools/setup_pi4_camera.py`（api.github.com，1 次修订 + 13 次取文件） | **可生成** ✅（消耗 13 次未认证 API 配额，上限 60/h） |
| 3 | `ckpts/yolo26m/yolo26m.pt` | 权重 | 44,255,705 | ModelScope `Ultralytics/YOLO26` | **可下载** ✅（11.4 MB/s） |
| 4 | `ckpts/pi4/model.safetensors` | 权重 | 1,995,767,812 | 仅 HF `yyfz233/Pi4`（无 MS 镜像） | ⛔ **受阻**（HF 线路） |
| 5 | `ckpts/sam-3d-body-dinov3/model.ckpt` | 权重 | 2,109,129,346 | ModelScope `facebook/sam-3d-body-dinov3` | **可下载** ✅（13.7 MB/s，sha 匹配） |
| 6 | `ckpts/sam-3d-body-dinov3/assets/mhr_model.pt` | 权重 | 696,110,248 | 同上 | **可下载** ✅（sha 匹配） |
| 7 | `ckpts/sam-3d-body-dinov3/model_config.yaml` | 配置 | 1,488 | 同上 | **可下载** ✅ |
| 8 | `checkpoints/flowhmr_latest/flowhmr_latest.ckpt` | 权重 | 1,841,702,021 | ModelScope `zkwang2001/flowhmr` | **可下载** ✅（10.8 MB/s，sha 匹配） |
| 9 | `checkpoints/flowhmr_latest/config.yml` | 配置 | 3,067 | 同上 | **可下载** ✅ |
| 10 | `assets/body_models/smplh/neutral/model.npz` | 权重 | 87,259,106 | HF `Tevior/smplh`（或 MANO 官方，需注册） | ⛔ **受阻**（HF 线路） |
| 11 | `assets/body_models/smpl_neutral_J_regressor.pt` | 权重 | 662,187 | `raw.githubusercontent.com/zju3dv/GVHMR/...` | **可下载** ✅（GitHub raw 实测可用） |
| 12 | `checkpoints/flowhmr_base/*`（可选） | 权重 | +1,841,700,869 | 同上（MS/HF） | 不需要（仅 base 模型对比/训练） |

**权重合计（不含可选 base）**：6,774,886,425 B = **6.77 GB（6.31 GiB）**；其中可走 ModelScope 的 4.83 GB，受阻的 2.08 GB（Pi4 + SMPL-H）。
`assets/body_models/*`、`ckpts/`、`checkpoints/` 均被 `FlowHMR/.gitignore` 忽略（见 §7），放权重不会污染 git。

### 1.5 本机已有可复用资产（避免重复下载）

| 资产 | 位置 | 状态 | 可复用性 |
|---|---|---|---|
| 已验证 venv 依赖轮子 | `~/.cache/uv/archive-v0`（6.9 GB，309 个归档） | ✅ 在 | **可离线重装**：`torch-2.5.1+cu118`（cp311，解包 1.6 GB）、`torchvision-0.20.1+cu118`、`ultralytics-8.4.216`、`accelerate-0.30.1`、`torchdiffeq-0.2.5`、`numpy-1.26.4`、`opencv_python-4.11.0.86`、`pytorch_lightning-2.6.6`、`supervision-0.30.9`、`timm-1.0.31`、`roma-1.8.0`、`webdataset-1.0.2`、`safetensors-0.8.0`、`transforms3d-0.4.2`、`yacs-0.1.8`、`braceexpand-0.1.7`、`einops-0.8.2`、`thop`、`ultralytics_thop-2.2.5`、`imageio-2.38.2`、`scipy-1.17.1`、`termcolor`、以及**两个已编译后处理扩展** `motion_correction-1.0.0`、`rgbmocap_correction-0.1.0` |
| uv 托管 Python | `~/.local/share/uv/python/cpython-3.11.18-linux-x86_64-gnu` | ✅ 在 | 3.11 环境无需下载解释器 |
| dinov3 torch.hub 缓存 | `~/.cache/torch/hub/facebookresearch_dinov3_main/`（2.7 MB） | ✅ 在 | SAM3D 的 DINOv3 backbone 用 `torch.hub.load(..., source="github")`，缓存命中后无需联网（见 §7.3） |
| torch 编译内核缓存 | `~/.cache/torch/kernels/reduction_prod_arch8.9_nvrtc11.8_…` | ✅ 在 | 旁证：本机曾成功运行 cu118 + Ada(sm_89) 的 torch |
| 上游源码副本 | `~/projects/FlowHMR-Windows`（git repo，417 MB，`4e52a18` v0.4.2） | ✅ 在 | 子模块代码（SHA 与上游 pinned 相同）；`flowhmr/model_sources.py` 提供 pinned 大小/sha256 与镜像 URL（衍生实现，已交叉核实） |
| 上次尝试的产物 | `~/projects/mocap_studio.prewipe-backup/`（`LOCAL_SETUP.md`、`sitecustomize.py`、`tools/npz_to_bvh.py`、`tools/bvh_to_fbx.py`、打补丁的 `CMakeLists.txt`） | ✅ 在 | **本次首选路线的直接依据**（§2） |
| 模型权重 | `~/.cache/huggingface`（不存在）、`~/.cache/torch/hub/checkpoints`（空）、`/data`（不存在）、磁盘全盘 >10 MB 的 `*.ckpt/*.safetensors/yolo*.pt/model.npz` 搜索 | ❌ 无 | **没有任何权重缓存，需全部下载** |
| 损坏文件（勿用） | `~/projects/FlowHMR-dl/*.tar.gz` | ❌ gzip `unexpected end of file` | 上次拉取被截断；只有 `fetch_repo.py`（jsDelivr 逐文件镜像脚本）可复用 |

---

## 2. 首选方案：按「预验证的 LOCAL_SETUP 路线」复建

`~/projects/mocap_studio.prewipe-backup/LOCAL_SETUP.md` 记录了 **2026-11-23 在同一台机器上已成功跑通**的完整配置（原环境目录 `~/projects/FlowHMR` 已被清理，需按记录复建）：

- Python **3.11.18**（uv 托管，非上游的 3.10）+ `torch 2.5.1+cu118` / `torchvision 0.20.1+cu118`
- 依赖全部走**阿里云 PyPI + 阿里云 pytorch-wheels/cu118**
- 替代资源：`jetjodh/sam-3d-body-dinov3`（公开 SAM3D 镜像）、`Tevior/smplh` 的 `neutral/model.npz`、jsDelivr 拉 sam-3d-body 代码、预置 dinov3 hub 缓存
- 权重合计 ~6.8 GB，全部来自 `hf-mirror.com`（当时 6–20 MB/s）
- 端到端：`python run_v2m_demo_generation.py assets/example/example.mp4` → `=== Done | ok=1 failed=0 ===`，**151 帧 27 s**；`--postprocess` 日志 `[RGBMocap correction] 151 frames, 0.22s`
- 两处本地补丁：`sitecustomize.py`（绕开 torch.hub 的 GitHub 探测）、`CMakeLists.txt` 放宽 Eigen 版本（仅为后处理编译）

### 2.1 该路线今天的可复现性（逐项实测）

| 环节 | LOCAL_SETUP 记录 | 今天实测（2026-12-05 23:05–23:25 +08:00） | 判定 |
|---|---|---|---|
| 阿里云 PyPI | 可用（~6 MB/s 量级） | `https://mirrors.aliyun.com/pypi/simple/` → 200（0.56 s） | ✅ 可用 |
| 阿里云 pytorch-wheels | `--find-links …/pytorch-wheels/cu118/` | 目录 → 200（0.08 s）；`…/cu118/torch/` → 404（扁平目录，符合 `--find-links` 用法） | ✅ 可用 |
| **uv 缓存**（新增优势） | 未提及 | 上次的 cp311 轮子**全部仍在** | ✅ **可零下载** |
| `hf-mirror.com` | 6–20 MB/s | 首页 200；小文件 1.4 KB/6 s；**FlowHMR ckpt 10 MB range → 90 s 只收到 685 KB（≈7.6 KB/s）** | ⛔ **已劣化，不能当主力** |
| HF 官方 | 慢 | 小文件 1.4 KB/2.5 s；5 MB range 超时（40 s） | ⛔ 大文件不可用 |
| **ModelScope**（LOCAL_SETUP 未用） | — | SAM `model.ckpt` 10 MB/0.76 s ≈ **13.7 MB/s**；FlowHMR ckpt 10 MB/0.97 s ≈ **10.8 MB/s**；`yolo26m.pt` 10 MB/0.92 s ≈ **11.4 MB/s**；**X-Linked-Etag 与上游 sha256 逐字节一致** | ✅ **首选渠道** |
| `jetjodh/sam-3d-body-dinov3` | 公开镜像 | 仍存在，`gated=False`；`model.ckpt` 2,109,129,346 B sha256 `b5a2f9d3…`、`mhr_model.pt` 696,110,248 B sha256 `352e271a…`，**与官方 pinned 值完全一致** | ✅ 存在且字节一致（但走 HF 线路，仅作备选） |
| `Tevior/smplh` | 84 MB neutral | 仍存在，`neutral/model.npz` 87,259,106 B sha256 `a60a7e29…`；另有 `smplh.tar.xz` 113,231,292 B | ✅ 存在，⛔ 走 HF 线路下载慢 |
| dinov3 hub 缓存 | 预置 | 目录仍在（`facebookresearch_dinov3_main`，含 `hubconf.py`/`dinov3/`） | ✅ 可复用 |
| Pi4 setup 脚本 | 跑通 | 修订 `32dfbea9…` 存在；`pi4/models/encoder.py` 可取（200）；脚本只需 api.github.com（本次实测 API 快） | ✅ 可复用 |
| 编译后处理 | 已编译 | uv 缓存内有 `motion_correction-1.0.0` / `rgbmocap_correction-0.1.0` | ✅ 可离线重装 |
| py3.11 解释器 | 3.11.18 | 仍在 `~/.local/share/uv/python/` | ✅ 可复用 |

**结论**：LOCAL_SETUP 路线**大部分仍可复现，且比当时更省（uv 缓存）**；唯一劣化项是 HF/hf-mirror 大文件带宽 —— 用 **ModelScope 替换 hf-mirror** 即可覆盖 SAM3D / FlowHMR / YOLO26m 三组资产。**剩余缺口只有 Pi4 与 SMPL-H 两个 HF-only 资产。**

### 2.2 可复制命令清单（按「在 `FlowHMR/` 内就地补齐」编写；尚未执行）

> 若选择其它运行时放置方案，只需把工作目录换成运行时根目录，`ckpts/`、`checkpoints/`、`assets/` 的相对位置保持不变（代码按包根解析这些路径，见 §7.3）。

```bash
# ── 0. 约定 ───────────────────────────────────────────────────────────────
export FH=/home/beargod/projects/mocap_studio/FlowHMR      # 运行时根（方案 A）
export PY=$FH/.venv/bin/python
cd "$FH"

# ── 1. Python 3.11 环境（解释器已在 uv 托管目录，无需下载） ─────────────
uv venv --python 3.11 .venv

# ── 2a. 依赖：优先复用 uv 缓存（离线，推荐先试） ──────────────────────────
uv pip install --python "$PY" --offline \
  --index-url https://mirrors.aliyun.com/pypi/simple/ \
  --find-links https://mirrors.aliyun.com/pytorch-wheels/cu118/ \
  -r requirements.txt -r tools/web/requirements.txt

# ── 2b. 若 2a 因缓存索引缺失失败：走阿里云（torch 单独装，避免被 PL 换成 CPU 版） ──
#   (1) 去掉 requirements.txt 里的 --extra-index-url 行与 torch/torchvision 两个 pin 行
sed -e '/--extra-index-url/d' -e '/^torch==/d' -e '/^torchvision==/d' requirements.txt > /tmp/req_no_torch.txt
printf 'torch==2.5.1+cu118\ntorchvision==0.20.1+cu118\nnumpy<2\n' > /tmp/constraints.txt
uv pip install --python "$PY" \
  --index-url https://mirrors.aliyun.com/pypi/simple/ \
  --find-links https://mirrors.aliyun.com/pytorch-wheels/cu118/ \
  torch==2.5.1+cu118 torchvision==0.20.1+cu118
uv pip install --python "$PY" \
  --index-url https://mirrors.aliyun.com/pypi/simple/ \
  --constraints /tmp/constraints.txt \
  -r /tmp/req_no_torch.txt -r tools/web/requirements.txt

# ── 3. sam-3d-body 代码（复用本机 SHA 相同的克隆，避免联网） ───────────────
rsync -a --exclude=.git \
  /home/beargod/projects/FlowHMR-Windows/third_party/sam-3d-body/ \
  third_party/sam-3d-body/
# 校验：HEAD 应等于上游 pinned（复制后无 .git，改用文件数/关键文件核对）
ls third_party/sam-3d-body/sam_3d_body/__init__.py

# ── 4. Pi4 相机代码（官方脚本，13 次 api.github.com 调用） ────────────────
python tools/setup_pi4_camera.py
cat third_party/pi4_camera/REVISION     # 期望 32dfbea9ce6268ea17446208a804710df9475c32

# ── 5. 权重：ModelScope（可下部分，含 sha256 校验） ───────────────────────
MS=https://www.modelscope.cn/models
mkdir -p ckpts/yolo26m ckpts/pi4 ckpts/sam-3d-body-dinov3/assets checkpoints/flowhmr_latest \
         assets/body_models/smplh/neutral

curl -fL --retry 3 -o ckpts/yolo26m/yolo26m.pt \
  "$MS/Ultralytics/YOLO26/resolve/master/yolo26m.pt"                       # 44,255,705
curl -fL --retry 3 -o ckpts/sam-3d-body-dinov3/model.ckpt \
  "$MS/facebook/sam-3d-body-dinov3/resolve/master/model.ckpt"              # 2,109,129,346
curl -fL --retry 3 -o ckpts/sam-3d-body-dinov3/assets/mhr_model.pt \
  "$MS/facebook/sam-3d-body-dinov3/resolve/master/assets/mhr_model.pt"     # 696,110,248
curl -fL --retry 3 -o ckpts/sam-3d-body-dinov3/model_config.yaml \
  "$MS/facebook/sam-3d-body-dinov3/resolve/master/model_config.yaml"       # 1,488
curl -fL --retry 3 -o checkpoints/flowhmr_latest/flowhmr_latest.ckpt \
  "$MS/zkwang2001/flowhmr/resolve/master/flowhmr_latest/flowhmr_latest.ckpt"  # 1,841,702,021
curl -fL --retry 3 -o checkpoints/flowhmr_latest/config.yml \
  "$MS/zkwang2001/flowhmr/resolve/master/flowhmr_latest/config.yml"        # 3,067

# 校验（sha256 均为上游 pinned / HF LFS 元数据交叉核实值）
sha256sum ckpts/sam-3d-body-dinov3/model.ckpt        # b5a2f9d305dd02626b967aa2e86021fba07065df66ce7a7e00ffb9664f150abf
sha256sum ckpts/sam-3d-body-dinov3/assets/mhr_model.pt # 352e271a6c42729c68554ceaea0c955e866970160c31e35506d782dc0f7377bc
sha256sum checkpoints/flowhmr_latest/flowhmr_latest.ckpt # b7eb06b119feaf5ad7287bafdb2fff38d42dfc22ea9d256f8cdd2ada26dfc53a
wc -c ckpts/yolo26m/yolo26m.pt ckpts/sam-3d-body-dinov3/model_config.yaml
wc -c checkpoints/flowhmr_latest/config.yml              # 3067

# ── 6. 关节回归器（GitHub raw 实测可用，662,187 B） ───────────────────────
curl -fL --retry 3 -o assets/body_models/smpl_neutral_J_regressor.pt \
  https://raw.githubusercontent.com/zju3dv/GVHMR/main/hmr4d/utils/body_model/smpl_neutral_J_regressor.pt

# ── 7. 两个 HF-only 资产（当前受阻，见 §8 R1） ────────────────────────────
# 7a. SMPL-H neutral（87,259,106 B, sha256 a60a7e29…）
#     渠道①HF 镜像 Tevior/smplh（慢）；渠道②MANO 官方注册后下载 smplh.tar.xz（人工）
# 7b. Pi4（1,995,767,812 B） 渠道仅 HF yyfz233/Pi4；无 MS 镜像
#     临时替代：--static_camera（无需 Pi4）或 --camera simplevo（CPU，需 pip install pycolmap）

# ── 8. 两处本地补丁（按需） ───────────────────────────────────────────────
# 8a. 绕开 torch.hub 的 GitHub 分支探测（慢网会卡住 SAM3D 首帧加载）
cp /home/beargod/projects/mocap_studio.prewipe-backup/.venv/lib/python3.11/site-packages/sitecustomize.py \
   .venv/lib/python3.11/site-packages/sitecustomize.py
# 8b. （仅当要 --postprocess）可用 uv 缓存离线重装已编译扩展：
uv pip install --python "$PY" --offline motion_correction rgbmocap_correction \
  || uv pip install --python "$PY" --no-build-isolation --no-deps \
       ./third_party/KimodoMotionCorrection ./third_party/RGBMocapCorrection
```

`sitecustomize.py`（来自 prewipe-backup，原文节选）把 `torch.hub._parse_repo_info` 改为优先从 `~/.cache/torch/hub/` 推断 ref，避免联网探测 `https://github.com/<owner>/<repo>/tree/main/`：

```python
def _parse_repo_info(github):
    if ":" in github:
        return _orig_parse(github)
    owner, name = github.split("/")
    for ref in ("main", "master"):
        if _os.path.exists(_os.path.join(_hub.get_dir(), f"{owner}_{name}_{ref}")):
            return owner, name, ref
    return owner, name, "main"
```

### 2.3 已知的有效性证据（来自 LOCAL_SETUP，非本次重跑）

| 证据 | 值 |
|---|---|
| 端到端 | `=== Done \| ok=1 failed=0 ===`，输入 `assets/example/example.mp4`（1080p/24fps/5.04 s/121 视频帧 → 30 fps 转码后 151 帧） |
| 耗时 | 151 帧 **27 s**（含检测/相机/SAM/生成；默认参数，未开 compile） |
| 后处理 | `[RGBMocap correction] 151 frames, 0.22s` |
| 输出 | `output/example/flowhmr_latest.npz`（`poses (T,52,3)`、`trans (T,3)`） |
| 环境 | Python 3.11.18 / torch 2.5.1+cu118 / 4090 / 驱动 620.73.04 |

---

## 3. 权重与校验值总表（已交叉核实）

| 文件 | 字节数 | sha256（pinned） | 许可 | gated |
|---|---:|---|---|---|
| `checkpoints/flowhmr_latest/flowhmr_latest.ckpt` | 1,841,702,021 | `b7eb06b119feaf5ad7287bafdb2fff38d42dfc22ea9d256f8cdd2ada26dfc53a` ✅MS-etag 相同 | FlowHMR Model Weights License（**非商业**） | 否 |
| `flowhmr_latest/config.yml` | 3,067 | `5deae01800c031975558bf9675819e8d1e24803414f692b8b5c2196b266c64d7` | 同上 | 否 |
| `ckpts/sam-3d-body-dinov3/model.ckpt` | 2,109,129,346 | `b5a2f9d305dd02626b967aa2e86021fba07065df66ce7a7e00ffb9664f150abf` ✅MS-etag/HF-LFS 相同 | SAM License（Meta，**gated/manual**） | **是**（官方仓库） |
| `…/assets/mhr_model.pt` | 696,110,248 | `352e271a6c42729c68554ceaea0c955e866970160c31e35506d782dc0f7377bc` ✅相同 | 同上 | 是 |
| `…/model_config.yaml` | 1,488 | `1012fc3f39cb5e90e3f8fbadf7bded31604bfafdce0321d17a7c1a2d3f08b88d` ✅MS-etag 相同 | 同上 | 是 |
| `ckpts/yolo26m/yolo26m.pt` | 44,255,705 | （HF API 未返回 LFS sha；以字节数 + MS 文件清单核对） | **AGPL-3.0**（Ultralytics） | 否 |
| `ckpts/pi4/model.safetensors` | 1,995,767,812 | （HF API 未返回 LFS sha） | **CC-BY-NC-4.0** | 否 |
| `assets/body_models/smplh/neutral/model.npz` | 87,259,106 | `a60a7e29d33f09ef1a6352907e2f485e161f471330ca40592764374063e751df`（Tevior 镜像值，**未与 MANO 官方比对**） | SMPL-H / MANO（**非商业研究**） | 官方站需注册 |
| `assets/body_models/smpl_neutral_J_regressor.pt` | 662,187 | `70e3213bd30fe8d8ce37b54675282745e406f915a51511a003aeff99b6da04cf` | GVHMR 公开资产（随仓库许可） | 否 |

**依据来源**：字节数/sha 来自 HF `api/models/<repo>?blobs=true`（`lfs.size` / `lfs.sha256`）、ModelScope `repo/files` 清单与 `X-Linked-Etag`（即 sha256）、以及 `FlowHMR-Windows/flowhmr/model_sources.py` 的 pinned 表（衍生实现，但三处独立来源互证）。**ModelScope 的 SAM3D / FlowHMR 文件与上游官方字节完全一致**，这一点对"用镜像替代 gated 渠道"的合规判断很关键（见 §8 R2）。

---

## 4. 网络与渠道矩阵（本次实测，决定方案可行性）

### 4.1 线路实测

| 目标 | 测试 | 结果 | 判定 |
|---|---|---|---|
| ModelScope（SAM3D `model.ckpt`） | 10 MB range | 10,485,760 B / 0.76 s ≈ **13.7 MB/s** | ✅ |
| ModelScope（FlowHMR ckpt） | 10 MB range | ≈ **10.8 MB/s** | ✅ |
| ModelScope（YOLO26m） | 10 MB range | ≈ **11.4 MB/s** | ✅ |
| HF 官方（`resolve` 小文件） | 1,488 B | 200，2.5 s | ✅（仅小文件） |
| HF 官方（yolo26m 5 MB range） | 5 MB | 40 s 超时 | ⛔ |
| HF 官方（Pi4 5 MB range） | 5 MB | 超时 | ⛔ |
| `hf-mirror.com` | 首页 / 小文件 / ckpt 10 MB | 200 / 1.4 KB 用 6 s / **90 s 仅 685 KB（7.6 KB/s）** | ⛔ |
| `download.pytorch.org` | 5 MB range | 372 KB / 60 s ≈ **6.2 KB/s** | ⛔ |
| `codeload.github.com`（zip） | 6 MB zip | 937 KB / 120 s 后超时 | ⛔ |
| `api.github.com` | 多个 JSON | 快速返回；本次调研消耗 < 20 次（上限 60/h） | ✅ |
| `raw.githubusercontent.com` | 小文本/662 KB 权重 | 199/200 正常 | ✅ |
| 阿里云 PyPI | 首页 | 200（0.56 s） | ✅ |
| 阿里云 pytorch-wheels | `…/cu118/` | 200（0.08 s） | ✅ |

> LOCAL_SETUP 在 2026-11-23 记录 hf-mirror 6–20 MB/s，今天同 URL 只有 7.6 KB/s —— **带宽状况是变量，不是常量**。文档里的"当前"结论需在真正动手时复测一次。

### 4.2 资产 × 渠道矩阵

| 资产 | ModelScope | HF 官方 | hf-mirror | 其它 |
|---|---|---|---|---|
| FlowHMR ckpt+cfg | ✅ 10.8 MB/s，sha 一致 | 🐢 | ⛔ | — |
| SAM3D 三件套 | ✅ 13.7 MB/s，sha 一致 | ⛔ gated（未认证 401） | ⛔ | ✅ 公开镜像 `jetjodh/sam-3d-body-dinov3`（sha 一致，走 HF 慢速线路，**仅作备选/校验**） |
| YOLO26m | ✅ 11.4 MB/s，大小一致 | 🐢 | ⛔ | ultralytics 自动下载（走 github，慢） |
| Pi4 | ❌ 无镜像（`yyfz233/Pi4` 在 MS 不存在） | 🐢→超时 | ⛔ 超时 | **无公开快速渠道** |
| SMPL-H neutral | ❌ 无镜像（尝试 `Tevior`/`AI-ModelScope`/`iic`/`zkwang2001` 等均 record not found） | 🐢 | ⛔ | MANO 官方（人工注册，~113 MB `smplh.tar.xz`） |
| J regressor | — | — | — | ✅ GitHub raw 可用 |

**SAM3D 渠道结论**：优先 **ModelScope 官方镜像**（匿名、快、etag=sha256 可校验），`jetjodh` 作为交叉校验/后备。两者字节一致，因此选择 ModelScope 不等于引入"来源不明的第三方权重"。**Pi4/SMPL-H 是真正的未解缺口。**

---

## 5. 许可与人工步骤

| 资源 | 许可 | 商用限制 | 需要人工做什么 | 本机现状 |
|---|---|---|---|---|
| FlowHMR 代码 | Apache-2.0 | 可用 | 无 | ✅ 已 vendored |
| **FlowHMR 权重** | FlowHMR Model Weights License（HF 卡片 `license: other`，README 指向模型卡） | **仅非商业**（LOCAL_SETUP 明确记录） | 无（公开仓库） | 可 MS 下载 |
| **SAM 3D Body 权重/代码** | SAM License（Meta），官方仓库 `gated: manual` | 受限（SAM License 条款；需遵守 Meta 使用条款） | 官方渠道需**申请访问 + hf 登录**；**本项目改为用 ModelScope 公开镜像绕过申请**（字节一致） | 可 MS 下载 |
| **SMPL-H / MANO** | Max Planck 非商业研究许可 | **禁止商业** | 官方需在 mano.is.tue.mpg.de **注册并接受许可**；本项目改用 HF 镜像 | ⛔ 待渠道 |
| **Pi4** | CC-BY-NC-4.0（HF 卡片） | **禁止商业** | 无（公开仓库） | ⛔ 待渠道 |
| **YOLO26m** | **AGPL-3.0**（Ultralytics） | **网络服务/分发触发 copyleft**；商用需 Ultralytics 商业许可 | 无 | 可 MS 下载 |
| YOLOX（不用） | Apache-2.0 | 可用 | — | 不需要 |
| VGGT-Omega（不用） | 见官方（gated） | — | — | 不需要 |
| PHC+（不用） | 见上游 | — | — | 不需要 |
| GVHMR J regressor | GVHMR 仓库许可 | 随仓库 | 无 | 可用 |

### 5.1 「可自动」vs「需要用户」清单

| 类别 | 项目 | 归谁 | 说明 |
|---|---|---|---|
| 可全自动 | Python 3.11 venv + 全部 pip 依赖 | Agent | uv 缓存命中，或阿里云（§2.2 步骤 1–2） |
| 可全自动 | sam-3d-body 代码 | Agent | 本机 SHA 相同的克隆 rsync（§2.2 步骤 3） |
| 可全自动 | pi4_camera 代码（13 文件） | Agent | `tools/setup_pi4_camera.py`（§2.2 步骤 4） |
| 可全自动 | SAM3D 三件套（2.81 GB） | Agent | ModelScope，sha256 可校验（§2.2 步骤 5） |
| 可全自动 | flowhmr_latest ckpt+cfg（1.84 GB） | Agent | ModelScope，sha256 可校验 |
| 可全自动 | yolo26m.pt（44 MB） | Agent | ModelScope，大小可校验 |
| 可全自动 | J regressor（662 KB） | Agent | GitHub raw |
| **需要用户（渠道）** | **Pi4 model.safetensors（1.86 GB）** | **用户/决策** | 仅 HF，当前线路不可用；需用户提供可用网络/离线文件，或接受 `--static_camera`/`simplevo` 降级 |
| **需要用户（渠道）** | **SMPL-H neutral（87 MB）** | **用户/决策** | HF 社区镜像慢；或用户注册 MANO 后人工下载 `smplh.tar.xz` |
| 需要用户（许可/法务） | FlowHMR 权重非商业 / SMPL-H / Pi4 CC-BY-NC / YOLO26 AGPL | **用户/法务** | 商业使用需授权或替换组件（§5） |
| 仅在坚持官方渠道时 | SAM3D HF 访问申请 + `hf login` | 用户 | 可用 ModelScope 镜像替代，故非必需 |

**一句话**：除 **Pi4 与 SMPL-H 两个权重文件**（以及许可决策）外，其余全部可自动化完成。

**法务提醒**：AGPL-3.0（YOLO26）与三项非商业许可（FlowHMR 权重、SMPL-H、Pi4）对"对外提供视频转骨骼服务"是实质性约束，建议在架构决策前做一次许可评估；必要时替换检测器（YOLOX/RT-DETR 等 Apache 方案）与相机方案。

---

## 6. Python 3.11 vs 3.10：事实与取舍

| 事实 | 证据 | 含义 |
|---|---|---|
| 上游文档写 `conda create -n flowhmr python=3.10`；`requirements.txt` 注释 "Validated with python 3.10, torch 2.5.1+cu118" | `FlowHMR/docs/install.md:29-38`、`FlowHMR/requirements.txt:2` | 3.10 是上游验证组合 |
| **没有** `pyproject.toml` / `setup.py` / `requires-python`；`FlowHMR` 靠 `sys.path` 导入 | `ls FlowHMR/pyproject.toml setup.py` → 不存在 | **无硬性 Python 版本约束** |
| `torch 2.5.1+cu118` 同时有 **cp310 与 cp311** linux 轮子 | `download.pytorch.org/whl/cu118/torch/` 目录实测 | 两个版本都能装 |
| 本机 uv 缓存里的 torch/torchvision 是 **cp311** 轮子 | `torch-2.5.1+cu118.dist-info/WHEEL` → `Tag: cp311-cp311-linux_x86_64` | **选 3.11 = 零下载；选 3.10 = 重下 ~2.4 GB torch**（且当前国际源仅 6 KB/s，只能走阿里云） |
| 本机已装 uv 托管 **CPython 3.11.18**；无 3.10 | `~/.local/share/uv/python/` | 3.11 立即可用；3.10 需 `uv python install 3.10`（3.10.22 可下载，~25 MB） |
| 3.11 上已**端到端验证**通过（151 帧 27 s） | LOCAL_SETUP §1 | 3.11 有实证，不是猜测 |
| `fbxsdkpy==2020.1.post2` 仅 py3.10 轮子，且托管在 `gitlab.inria.fr` | LOCAL_SETUP §3.2 | 唯一 3.10 独占项；**FBX 不在目标内**，且已有 BVH 替代路线（`prewipe-backup/tools/npz_to_bvh.py` + `bvh_to_fbx.py`，FK 往返误差 0.0009 mm） |

**结论**：**选 Python 3.11**（缓存命中 + 本机已验证）；3.10 只在"必须用 fbxsdkpy 出 FBX"时才值得，而该需求已用 BVH 路线替代。上游文档的 3.10 是"验证组合"而非硬要求。

---

## 7. 运行时放置方案评估（决策留给用户）

### 7.1 git 事实（实测）

| 事实 | 命令/证据 |
|---|---|
| `FlowHMR/` 跟踪 228 个文件，当前工作区干净 | `git ls-files FlowHMR \| wc -l`；`git status --porcelain` 0 行 |
| 四个空子模块目录**没有被忽略** | `git check-ignore -v FlowHMR/third_party/{sam-3d-body,YOLOX,vggt-omega,PerpetualHumanoidControl}/x.py` → 均 `NOT IGNORED` |
| `third_party/pi4_camera/` **被忽略** | `FlowHMR/.gitignore:40: third_party/pi4_camera/` |
| `ckpts/`、`checkpoints/`、`assets/body_models/*` **被忽略** | `FlowHMR/.gitignore:16 / :14 / :8`（`assets/body_models/README.md` 例外） |
| `.runtime/` **未在根 `.gitignore` 中** | 根 `.gitignore` 只有 `.venv/`、`__pycache__/`、`target/`、`node_modules/`、`output/`、`*.log` |
| 空目录对 git 不可见（所以现在 `git status` 干净） | git 不跟踪空目录；放入内容后才会显示 |
| 若把 sam-3d-body 代码放进去，预计新增 **105 个 untracked 条目** | `git -C FlowHMR-Windows/third_party/sam-3d-body ls-files \| wc -l` = 105 |

### 7.2 三种方案

| 方案 | 做法 | 优点 | 缺点/事实 | 复现性 | 升级 | 权重共享 |
|---|---|---|---|---|---|---|
| **(a) 就地补齐 `FlowHMR/`** | 权重进 `ckpts/`+`checkpoints/`（已忽略）；sam-3d-body 复制进 `third_party/`（未忽略）；pi4 脚本生成（已忽略） | 与上游路径完全一致，**零代码改动**（`REPO_ROOT` 等相对路径天然正确）；正是 LOCAL_SETUP 已验证的形态 | 4 个子模块目录未忽略 → `git status` 出现 ~105 条 untracked；消除噪声需**改 `FlowHMR/.gitignore`**（修改"不可改动基线"） | 高（快照+补丁可记录） | 需重新复制/校验 | 直接 | 
| **(b) 仓库内 gitignored 运行时 `.runtime/flowhmr/`** | 在 `.runtime/` 再放一份完整运行时（源码 + 子模块 + ckpts/assets），生产代码用 env var 指向它 | 不碰 `FlowHMR/` 基线；可并存多版本；仓库内可追溯 | 需**给根 `.gitignore` 加 `.runtime/`**；需再取一份上游源码（codeload 被墙 → 用 jsDelivr `fetch_repo.py` 或 GitHub API tarball，约 3 MB）+ 子模块（本地 rsync 24 MB）；`ckpts/assets` 需自带或 symlink（代码按包根解析）；`FlowHMR/.gitignore` 不会自动作用于 `.runtime/flowhmr/` 内部（git 只看根规则 → 权重需显式忽略） | 高 | 独立升级，互不影响 | 需 symlink 或 env（`HF_HOME`、权重目录） |
| **(c) 仓库外克隆**（如 `~/flowhmr-runtime/`） | 同 (b)，但在仓库外 | 对仓库零侵入，最省心 | 不在版本控制内，换机/重装无据可查；需 env var 或文档记录路径 | 中（靠文档） | 独立 | 同 (b) |

### 7.3 与代码耦合的事实（影响 (b)(c)）

- 所有资源路径**以 `FlowHMR/` 包根为基准**解析：`run_v2m_demo_generation.py` 的 `REPO_ROOT`、`runtime_sam_features.py:15` 的 `_repo_root`、`server.py:36` 的 `REPO_ROOT`、`runtime_camera_backends.py:124` 的 `Path(__file__).parents[2] / CAMERA_WEIGHTS["pi4"]`。→ 运行时目录内**必须同时有** `ckpts/`、`checkpoints/`、`assets/body_models/`、`third_party/pi4_camera/`、`third_party/sam-3d-body/`。
- `sam-3d-body` 通过 `sys.path.insert(0, third_party/sam-3d-body)` 导入，**不需要 pip install**（子模块仓库无 `pyproject.toml`，顶层就是 `sam_3d_body/` 包）。→ 方案 (a)/(b)/(c) 都只需放对目录。
- `pi4_camera` 通过 `from third_party.pi4_camera.encoder import …` 导入（`third_party` 作为命名空间包），必须位于包根下的 `third_party/`。
- `torch.hub.load("facebookresearch/dinov3", …)` 使用**全局** `~/.cache/torch/hub`，与运行时目录无关 → 三种方案共享同一份 dinov3 缓存。

**建议（供决策）**：若目标是"尽快跑通且最少改动"，选 **(a)** 并只加一行忽略规则（`third_party/sam-3d-body/`）；若目标是"长期基线不可变 + 可多版本共存"，选 **(b)**（加根 `.gitignore` 的 `.runtime/`，权重与 `FlowHMR/` 共享用 symlink）。

---

## 8. 冒烟测试里程碑（建议顺序，失败即刻定位）

> 原则：先 CPU/元数据级检查，再单模型加载，最后端到端；每步都给"期望输出"，避免把问题拖到 30 分钟后才暴露。

| # | 检查 | 命令 | 期望 | 预估耗时 |
|---|---|---|---|---|
| M0 | 环境 | `.venv/bin/python -c "import torch, ultralytics; print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_name(0))"` | `2.5.1+cu118 True NVIDIA GeForce RTX 4090` | 10 s |
| M1 | 权重齐全 | 对照 `run_v2m_demo_generation.py: check_files()` 的 5 条 + ckpt | 无 `missing files` 退出 | 1 s |
| M2 | SMPL-H | `.venv/bin/python -c "from flowhmr.core.bodymodels.smpl_skeleton import SMPLSkeleton; m=SMPLSkeleton(); print(m.J_regressor.shape)"` | 不抛异常（依赖 `assets/body_models/smplh/neutral/model.npz` + `smpl_neutral_J_regressor.pt`） | 10 s |
| M3 | SAM3D 单模型加载 | `python -c "import torch; from flowhmr.utils.runtime_sam_features import build_sam3d_extractor; e=build_sam3d_extractor(torch.device('cuda')); print('ok')"` | `Loading SAM 3D Body model...` → `ok`（bf16，约 2.0 GB 权重） | 30–90 s |
| M4 | 检测器 | `python -c "from ultralytics import YOLO; m=YOLO('ckpts/yolo26m/yolo26m.pt'); print(len(m.predict('assets/example/example.mp4', classes=[0], imgsz=640, verbose=False)))"` | 返回 1 个 result，无异常 | 30–60 s |
| M5 | Pi4 代码+权重 | `python -c "import sys; sys.path.insert(0,'.'); from third_party.pi4_camera.encoder import Encoder; print('ok')"` | `ok`（仅代码，不含权重） | 5 s |
| M6 | **端到端（跳过 Pi4）** | `python run_v2m_demo_generation.py assets/example/example.mp4 --static_camera` | `=== Done \| ok=1 failed=0 ===`；`output/example/flowhmr_latest.npz`（`poses (151,52,3)`、`trans (151,3)`） | ~30 s + 模型加载 1–3 min（首跑含 SAM 编译/预热） |
| M7 | 端到端（默认相机） | `python run_v2m_demo_generation.py assets/example/example.mp4 --camera pi4` | 同上；另生成 `example_pi4_camera.npz` | ~40–60 s |
| M8 | Web demo | `python app.py --port 8080 --device cuda:0` | 日志 `FlowHMR web demo ready`；上传 example.mp4 后出结果 | 启动 ~1 min |

**注意**：M6 的 `--static_camera` 会跳过相机估计（用常量位姿 + 近似内参），但**仍需要** SAM3D / FlowHMR / SMPL-H / YOLO26m；它只是把 Pi4 依赖从关键路径上摘掉。这是当前带宽条件下最快拿到"端到端跑通"的路径。

---

## 9. 耗时与显存估算

### 9.1 磁盘与下载时间

| 项 | 大小 | 渠道 | 预估 |
|---|---:|---|---|
| Python 依赖（venv） | uv 缓存可复用（archive 解包 torch 1.6 GB + 其余）；硬链接到 `.venv`，占盘约 2–4 GB | uv cache（离线） | **2–5 min**（仅链接/编译元数据） |
| 依赖（若缓存不可用，重下） | torch+vision ~2.4 GB、其余 ~1 GB | 阿里云 | 约 10–15 min |
| 权重（MS 可下 4.83 GB） | SAM3D 2.81 GB + FlowHMR 1.84 GB + YOLO 0.04 GB + cfg | ModelScope @ ~11 MB/s | **7–9 min** |
| 权重（HF-only 2.08 GB） | Pi4 1.86 GB + SMPL-H 0.087 GB | HF/hf-mirror 当前 0.6–7.6 KB/s | ⛔ **1 小时–数天，不可行** |
| sam-3d-body 代码 | 24 MB（排除 .git） | 本地 rsync | < 5 s |
| 合计（不含受阻项） | 新增磁盘 ≈ **7–9 GB**（2.2 T 可用） | | **≈ 20–30 min** |

### 9.2 显存（4090 24 GB）

上游基准（**A100-SXM4-80GB**，`docs/performance.md`，300 帧 1080p）：

| 场景 | 时间 | 峰值 VRAM |
|---|---:|---:|
| SAM-only，Lite chunk 16（eager，**FlowHMR 默认 chunk**） | 21.77 s | **8.01 GiB** |
| SAM-only，Lite chunk 32（eager） | 19.77 s | 11.96 GiB |
| 端到端 static + 原版 SAM | 166.90 s | 6.16 GiB |
| 端到端 static + Lite chunk32 + compile | 27.22 s | 10.82 GiB |
| 端到端 VGGT interval 1 | 237.87 s | **31.69 GiB** ⚠️ |
| 端到端 VGGT interval 10 | 29.47 s | 17.22 GiB |
| 生成（latest，300 帧） | 0.79 s | 1.99 GiB（allocated） |

**对本机的判断**：
- **默认链路（Pi4 + SAM chunk16 + flowhmr_latest）**：SAM 阶段约 8 GiB（A100 实测）叠加 FlowHMR 0.46B fp32 权重 ~1.8 GB、YOLO26m ~0.2 GB，**预计峰值 9–12 GiB，24 GB 有充足余量** 🧪。旁证：LOCAL_SETUP 在本机 4090 上用 `--sam_chunk_size 32 --postprocess` 跑通（**未记录显存**）。若 OOM，按文档降 chunk：`16 → 8 → 4`。
- **`--camera vggt` 不可用**：A100 上 interval=1 已 31.69 GiB > 24 GB；如需 VGGT 必须 `--camera_interval 10+`（17.22 GiB，仍紧）。
- **Pi4 显存随采样帧数线性增长**（代码事实：`runtime_camera_backends.py:139-146` 一次性 `np.stack` 全部采样帧后单次 forward；151 帧 interval=1 时 batch=151）→ 若 Pi4 阶段 OOM，用 `--camera_interval 8/10`（文档推荐）或 `--static_camera`。🧪
- **并发**：Web server 是单 worker 队列（`server.py: worker_loop`，jobs 串行），不存在多任务叠加显存的问题；但 `build()` **启动即加载** detector+SAM3D+FlowHMR+SMPL 全部模型，常驻约 6–8 GiB。
- **本地 CPU 内存**：151 帧 1080p 解码 ≈ 0.9 GB + PIL 副本，62 GB 内存无压力。

### 9.3 时间估算（本机，151 帧）

- 首跑：模型加载 1–3 min（SAM3D 2 GB + FlowHMR 1.8 GB 从磁盘读 + bf16 转换）+ 推理 ~27 s（LOCAL_SETUP 实测）= **约 2–4 min**。
- 后续跑：若复用 `output/example/` 下缓存的 detection/camera/SAM 特征（`--overwrite` 关闭时），可快很多；改 checkpoint 不影响特征缓存。
- 开 `FLOWHMR_SAM_COMPILE=1` 首次会多 1–3 min 编译（之后 300 帧从 21.77 s → 17.78 s，A100 数据），本机小视频收益有限，可不开。

---

## 10. 风险登记

| ID | 风险 | 等级 | 触发/证据 | 影响 | 缓解 | 验证方式 |
|---|---|---|---|---|---|---|
| **R1** | **Pi4（1.86 GB）与 SMPL-H（87 MB）无快速渠道** | **高（当前阻塞）** | 实测：HF 5 MB range 超时；hf-mirror 7.6 KB/s；两者均无 ModelScope 镜像（`yyfz233/Pi4`、`Tevior/smplh` 在 MS 均 record not found） | 默认相机链路与身体模型缺失，无法跑默认路径 | ① 先 `--static_camera` 跑通（不依赖 Pi4）；② 用 `--camera simplevo`（CPU，需 `pip install pycolmap`）替代 Pi4；③ 择时复测 hf-mirror/HF（11-23 曾达 6–20 MB/s）；④ 由用户侧网络或把 Pi4 镜像到可及的存储 | `curl -r 0-10485759` 测速；文件 sha/大小核对 |
| **R2** | **SAM3D 官方仓库 gated（manual）** | 高 | HF API `gated: manual`；未认证 `resolve` 返回 **401**（实测） | 官方渠道需人工申请，无法自动化 | 用 ModelScope 镜像（`X-Linked-Etag` = 上游 sha256，字节一致，实测 13.7 MB/s）；`jetjodh` 镜像做交叉校验 | `sha256sum` 对比 pinned 值 |
| **R3** | **许可：权重非商业 + YOLO26 AGPL** | 高（法务） | README/模型卡：FlowHMR 权重 `license: other`（LOCAL_SETUP：仅非商业）；Pi4 CC-BY-NC-4.0；SMPL-H 非商业研究；YOLO26 AGPL-3.0 | 商业/对外服务可能违规 | 架构评审前做许可评估；必要时替换检测器（YOLOX/RT-DETR，Apache）与相机方案；申请商业授权 | 法务确认 |
| **R4** | `torch.hub.load` GitHub 分支探测在慢网卡死 | 中 | 代码事实 `sam_3d_body/models/backbones/dinov3.py:15`；codeload 实测 7.8 KB/s | SAM3D 首次加载挂起 | ① 已预置 `~/.cache/torch/hub/facebookresearch_dinov3_main`（实测在）；② 装 `sitecustomize.py`（prewipe-backup 提供，已验证） | M3 里程碑在断网/限速下能过 |
| **R5** | 子模块代码放入 `FlowHMR/third_party/` 导致 git 噪声 | 中 | `git check-ignore` 显示 4 个目录**未忽略**；放入后约 105 条 untracked | 污染"基线"工作树、review 噪声 | 加 1 行忽略规则；或采用方案 (b)(c) 把运行时移出 | `git status --porcelain` 复核 |
| **R6** | Python 版本选错（3.10 vs 3.11）导致重复下载/未验证组合 | 中 | 上游文档写 3.10；本机缓存与实证都是 3.11；`fbxsdkpy` 仅 3.10 | 多下载 2.4 GB（当前国际源 6 KB/s）、或引入未验证组合 | 选 3.11（§6）；FBX 用 BVH 路线 | M0 检查 torch 版本；M6 端到端 |
| **R7** | `pytorch-lightning` 把 torch 换成 CPU 版 | 中 | SAM3D `utils/logging.py` 直接 `from pytorch_lightning.utilities import rank_zero_only`（**必需**），`requirements` 有 `pytorch-lightning>=2.0` | 装完 torch 变 CPU 版，`cuda.is_available()` False | 用 constraints 钉 `torch==2.5.1+cu118`/`torchvision==0.20.1+cu118`/`numpy<2`（LOCAL_SETUP 已验证） | M0 |
| **R8** | 显存不足（VGGT / Pi4 大批量 / chunk 过大） | 中 | A100 VGGT interval1 = 31.69 GiB；Pi4 batch 随帧数线性增长（代码事实）；默认 chunk16 ≈ 8 GiB | OOM 中断 | 不开 VGGT；`--camera_interval 10`；`--sam_chunk_size 8/4`；`--static_camera` | 跑 M6/M7 时看 `nvidia-smi` |
| **R9** | GitHub API 限流（Pi4 脚本 13 次调用） | 低 | 未认证 60 次/h；本次已消耗约 20 次 | 脚本中途失败 | 重试/等待；或 `GITHUB_TOKEN`；或直接 jsDelivr 拉 `yyfz/Pi4` 同 13 个文件后按 `pi4_camera` 布局摆放并写 `REVISION` | `cat third_party/pi4_camera/REVISION` |
| **R10** | 后处理编译失败（CMake 4.x + Eigen 5） | 低（可选功能） | LOCAL_SETUP 记录：Eigen 5 不声明 3.3 兼容 → 原 `find_package(Eigen3 3.3 CONFIG)` 失败并尝试从 GitLab 拉源码（被墙会挂住）；需 `CMAKE_POLICY_VERSION_MINIMUM=3.5` | `--postprocess` 不可用 | 用 prewipe-backup 的补丁（`find_package(Eigen3 CONFIG QUIET)`）+ `CMAKE_ARGS="-DEigen3_DIR=/usr/share/eigen3/cmake -DCMAKE_POLICY_VERSION_MINIMUM=3.5"`；或直接用 uv 缓存里已编译的 `motion_correction`/`rgbomap_correction` | M6 + `--postprocess` 日志出现 `[RGBMocap correction]` |
| **R11** | 第三方镜像可信度 | 中 | `Tevior/smplh` 是社区镜像（HF 上声明 Apache-2.0，**并非** SMPL-H 的真实许可）；`jetjodh` 同理 | 供应链/许可风险 | 优先 ModelScope 官方镜像（etag=sha256 可校验）；SMPL-H 用"FK/关节数结构校验 + 端到端结果合理性"验证；正式发布前走官方授权渠道 | sha256 + M6 产物形状/数值合理性 |
| **R12** | uv 缓存被清理（磁盘压力） | 低 | 缓存 6.9 GB | 需改走阿里云重下（10–15 min，可接受） | 不主动 `uv cache clean`；如清理则按 §2.2 2b 走阿里云 | `du -sh ~/.cache/uv` |
| **R13** | `--postprocess`/FBX 等非目标功能误入关键路径 | 低 | `requirements-phc.txt`、`fbxsdkpy` 都非 V2M 必需 | 拖长搭建时间 | 严格按 §1.3 的必需集合安装；FBX 走 BVH | 检查 pip 安装列表无 PHC 依赖 |

---

## 11. 需要用户决策的事项

1. **运行时放置**：方案 (a) 就地补齐（最快、改动最小、但需加 1 行 ignore）/ 方案 (b) `.runtime/` 独立运行时（基线不可变，需加根 ignore + 再取源码）/ 方案 (c) 仓库外。→ 影响"基线可改动性"与后续升级策略。
2. **许可可接受性**：FlowHMR 权重、SMPL-H、Pi4 为**非商业**，YOLO26 为 **AGPL-3.0**。若目标是商业产品，需决定是否换检测器/相机方案或取得商业授权。
3. **Pi4 是否必须**：若短期拿不到 1.86 GB 权重，是否接受先以 `--static_camera`（固定机位）或 `--camera simplevo`（CPU 相机）作为可用版本？
4. **Python 3.11 是否可接受**（推荐，本机已验证、缓存命中）vs 坚持上游 3.10。
5. **镜像来源政策**：是否接受 ModelScope 社区镜像（`zkwang2001/flowhmr`、`facebook/sam-3d-body-dinov3` 转存）与 HF 社区镜像（`Tevior/smplh`）作为合规来源；还是必须走官方 gated/MANO 人工申请。
6. **后处理 / FBX 是否在近期范围**（决定是否需要编译 Kimodo 与 BVH 管线）。

---

## 12. 附录：证据与引用

### 12.1 外部来源（primary sources）

- 上游 commit 与 tree：`https://api.github.com/repos/flowhmr/flowhmr/commits/269e76ca`（→ `269e76caad020bd0c02ac6f4eec82ea7a5f3f985`，tree `e67c6f1a…`）；`https://api.github.com/repos/flowhmr/flowhmr/git/trees/f702ddff…`（third_party 子树，含 4 个 gitlink SHA）；`.gitmodules` blob `712542857c…`
- HF 模型元数据：`https://huggingface.co/api/models/fafsaf1/flowhmr-0.46B?blobs=true`、`Ultralytics/YOLO26`、`yyfz233/Pi4`、`facebook/sam-3d-body-dinov3`（`gated: manual`）、`jetjodh/sam-3d-body-dinov3`、`Tevior/smplh`
- SAM3D gated 验证：`https://huggingface.co/facebook/sam-3d-body-dinov3/resolve/main/model_config.yaml` → **401**
- SAM 3D Body 官方安装与许可：`https://github.com/facebookresearch/sam-3d-body`（README/INSTALL.md @ `b5c765a0`；`INSTALL.md` 明确"need to request access"）；代码依赖证据：`sam_3d_body/models/backbones/dinov3.py`（`torch.hub.load(..., source="github")`）、`sam_3d_body/utils/logging.py`（`pytorch_lightning.utilities.rank_zero_only`）、`sam_3d_body/__init__.py`（导出 `SAM3DBodyEstimator`/`load_sam_3d_body`）
- ModelScope API：`https://www.modelscope.cn/api/v1/models/facebook/sam-3d-body-dinov3`、`.../repo/files?Revision=master&Root=`、`.../resolve/master/<file>`（`X-Linked-Etag` = sha256）；`zkwang2001/flowhmr`（`flowhmr_latest/flowhmr_latest.ckpt` 1,841,702,021 B，etag `b7eb06b1…`）；`Ultralytics/YOLO26`（`yolo26m.pt` 44,255,705 B）
- PyTorch 轮子索引：`https://download.pytorch.org/whl/cu118/torch/`（`torch-2.5.1%2Bcu118-cp310/cp311-linux_x86_64.whl` 均存在）、`.../torchvision/`（`0.20.1+cu118` cp310/cp311）
- PyPI：`https://pypi.org/pypi/ultralytics/8.4.216/json`（存在，`requires_python>=3.8`）、`pycocotools`（cp310/cp311 manylinux 轮子存在）
- NVIDIA 官方兼容性说明：
  - CUDA 13.5 Release Notes §2.2：**"The CUDA driver is backward compatible: applications compiled against a particular CUDA Toolkit version continue to work on subsequent (later) driver releases."** 以及 Table 3（CTK 11.x 最低驱动 450.80.02）；`https://docs.nvidia.com/cuda/cuda-toolkit-release-notes/index.html`
  - CUDA Compatibility "Why CUDA Compatibility"：driver 比 runtime 新 → **Backwards compatibility**，**Requirements: None**；`https://docs.nvidia.com/deploy/cuda-compatibility/why-cuda-compatibility.html`
  - 结论：**torch 2.5.1+cu118（CUDA runtime 11.8）跑在驱动 620.73.04（CUDA 13.5 UMD）上属于官方保证的"新驱动跑旧 toolkit"情形；4090 为 Ada sm_89，不在 CUDA 13.0 移除的 Maxwell/Pascal/Volta 之列**；旁证是本机 `~/.cache/torch/kernels/*_nvrtc11.8_*` 与 3.11 端到端记录。

### 12.2 本地来源

- `FlowHMR/docs/install.md`（V2M setup 表、子模块、权重布局、许可备注）、`docs/performance.md`（A100 时延/VRAM）、`docs/inference.md`（CLI 选项与加速开关）、`docs/params.md`（`--static_camera`/`--camera_interval` 语义）、`docs/resources.md`（资源布局）、`docs/web_demo.md`
- `FlowHMR/requirements.txt`、`FlowHMR/tools/web/requirements.txt`、`FlowHMR/tools/setup_pi4_camera.py`、`FlowHMR/run_v2m_demo_generation.py`、`FlowHMR/tools/web/server.py:78`、`FlowHMR/flowhmr/utils/{perception_options,runtime_sam_features,runtime_camera_backends,runtime_video_processing,sam_compile}.py`、`FlowHMR/flowhmr/pipeline/v2m_inference.py`
- `~/projects/mocap_studio.prewipe-backup/LOCAL_SETUP.md`（本机已跑通记录：3.11/27 s/镜像/补丁）、同目录 `.venv/.../sitecustomize.py`、`third_party/KimodoMotionCorrection/CMakeLists.txt`（Eigen 补丁）、`tools/npz_to_bvh.py`、`tools/bvh_to_fbx.py`
- `~/projects/FlowHMR-Windows/flowhmr/model_sources.py`（pinned 大小/sha/镜像 URL，已与 HF/MS 元数据交叉核实）、`third_party/*`（子模块 SHA 对照）
- `~/projects/FlowHMR-dl/fetch_repo.py`（jsDelivr 镜像脚本；同目录 tar.gz 已损坏）
- 实测环境：`nvidia-smi`、`~/.cache/uv`（cp311 轮子清单）、`~/.cache/torch/hub`（dinov3 缓存）、`~/.local/share/uv/python`（cpython-3.11.18）

### 12.3 本次调研的方法与局限

- **未安装、未下载大文件**：所有"可下载"判断基于 HTTP 状态/大小/etag/sha256 与 10 MB range 测速；未真正落盘 6.8 GB 权重，也未创建 venv 实测离线安装。
- 测速受时段与线路影响（与 11-23 相比 hf-mirror 从 6–20 MB/s 降到 7.6 KB/s），**执行前需复测**。
- 显存/时延对本机的推断基于 A100 公开数据 + 代码路径分析，**未有 4090 实测数字**；LOCAL_SETUP 只记录"跑通 + 27 s"，未记显存。
- `Tevior/smplh` 的 neutral `model.npz` 只做了 sha256 与"上次跑通"的间接验证，**未与 MANO 官方字节比对**（官方渠道需人工注册）。

---

## 13. TODO（本次未完成核验项，执行前请补）

| # | TODO | 为什么没做 | 建议补齐方式 | 阻塞级别 |
|--:|---|---|---|---|
| T1 | **复测 hf-mirror / HF 大文件带宽** | 本次耗时约束；已测到 7.6 KB/s 与超时，但线路可能随时段变化 | 执行前跑 `curl -r 0-10485759 -o /dev/null -w '%{speed_download}' <url>`；若恢复 >1 MB/s，Pi4/SMPL-H 可直接补 | **高**（决定 R1 是否解除） |
| T2 | **Pi4 的可替代渠道** | 未找到 ModelScope 镜像；未逐一尝试国内其他托管（夸克/百度网盘、公司内网镜像） | 搜索/询问社区是否有 `yyfz233/Pi4` 的国内镜像；或在可用网络下一次性下载后离线保存 | **高** |
| T3 | **4090 实测显存** | 未安装、未运行 | 跑 M6/M7 时用 `nvidia-smi --query-gpu=memory.used --format=csv -l 1` 逐阶段记录（SAM / Pi4 / 生成） | 中 |
| T4 | **uv 缓存离线安装实测** | 未创建 venv（遵守"不实际安装"约束） | `uv venv --python 3.11 .venv && uv pip install --offline -r requirements.txt -r tools/web/requirements.txt`，记录是否全部命中缓存 | 中 |
| T5 | **Tevior SMPL-H 与 MANO 官方字节一致性** | 官方需人工注册，无法获取对照 | 若能拿到官方 `smplh.tar.xz`（113,231,292 B），解出 `neutral/model.npz` 比对 sha256 | 中 |
| T6 | **SAM3D 在 4090 上 bf16 加载与推理** | 未运行（M3） | 见 §8 M3；4090 支持 BF16 Tensor Core，预期不做 fp16 转换（代码 `_maybe_convert_backbone_to_fp16`） | 中 |
| T7 | **`--camera simplevo` 可用性**（pycolmap 轮子） | 未测；仅作为 Pi4 的备选 | `pip install pycolmap==3.12.6` 后跑 `--camera simplevo`，确认 cp311 轮子存在且能建图 | 低 |
| T8 | **上游 `269e76ca` 与 FlowHMR-Windows 行为差异** | 本次只对齐子模块 SHA，未 diff 主仓代码 | 若采用 FlowHMR-Windows 的某个脚本/补丁，需回到 `FlowHMR/` 快照核对对应实现（AGENTS.md 要求） | 低 |
| T9 | **许可条款原文核对**（FlowHMR 权重 License、SAM License） | 只读到 README/卡片摘要 | 正式商用前由法务读原文 | 中（法务） |
