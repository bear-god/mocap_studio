# AGENTS.md

本文件为在此仓库中工作的 AI 编码代理提供指引。与用户交互使用简体中文。

## 仓库现状

`mocap_studio` 是一个私有的、本机的视频动捕工具项目。**当前只是一个起点**：仓库根只有上游 FlowHMR 的快照与一份本地说明，二次开发尚未开始。

```
.
├── .gitignore
└── FlowHMR/          # 上游快照，228 个文件，无 .git
```

- 上游：<https://github.com/flowhmr/flowhmr>
- 快照 commit：`269e76ca`（`main`，2026-11-25）
- 以纯文件形式入库（`.git` 已移除），见 `git log` 的首次提交
- 未做任何修改；四个子模块目录为空占位

## 硬约束

1. **`FlowHMR/` 是 vendored 的上游代码。** 不要以「整理」为名批量移动、重命名或格式化它：上游脚本以自身目录为根（`Path(__file__)` 推导 + `os.chdir(REPO_ROOT)`），整体搬动会破坏这种自定位。
2. **新代码写在外层**，通过明确的入口调用上游；不要在上游内部扩散改动。必须改上游文件时，在提交信息里写清「改了哪个上游文件、为什么」。
3. 上游没有 `pyproject.toml` / `setup.py`，`flowhmr` **不是可安装包**，不能用 `pip install -e`；import 依赖脚本所在目录或显式 `sys.path` 注入。
4. `third_party/` 没有 `__init__.py`，是 namespace package；默认相机后端靠 `third_party.pi4_camera` 解析，要求 `FlowHMR/` 在 `sys.path` 上。**调用上游时把 `sys.path` 和工作目录都固定在 `FlowHMR/`，不要把仓库根也塞进去**，否则命名空间会合并、SMPL 路径会在加载模型时才失败。

## 环境（已清空，需重建）

`.venv` 与全部模型权重在仓库重建时被删除。重建依据在仓库之外：

- `~/projects/mocap_studio.prewipe-backup/LOCAL_SETUP.md` —— Arch Linux / RTX 4090 / uv / Python 3.11 / torch 2.5.1+cu118 / 国内镜像 / 权重清单
- 同一目录下有 `sitecustomize.py`（绕开 `torch.hub` 的 GitHub 探测）、Kimodo `CMakeLists.txt`（Eigen 5 版本约束放宽）、`tools/npz_to_bvh.py` + `tools/bvh_to_fbx.py`（替代 `fbxsdkpy` 的 BVH 导出链路）

权重约 6.8GB，落在 `FlowHMR/checkpoints/`、`FlowHMR/ckpts/`、`FlowHMR/assets/body_models/`，这三处均被 `.gitignore` 忽略，**不入库**。

`--postprocess` 需要先编译 `FlowHMR/third_party/{KimodoMotionCorrection,RGBMocapCorrection}`（C++17 + CMake + Eigen）。

## 运行

上游脚本自定位，并把相对路径按自身根解析：

```bash
cd FlowHMR
python run_v2m_demo_generation.py assets/example/example.mp4
python app.py --port 8080 --device cuda:0        # Web 演示
```

`train_v2m.py` 不会 `chdir`，必须在 `FlowHMR/` 下启动。CLI 输出根写死为 `FlowHMR/output/`。

## 已知空缺

- `FlowHMR/third_party/{PerpetualHumanoidControl,YOLOX,vggt-omega,sam-3d-body}` 是空目录；`.git` 已移除，无法再 `git submodule update`。`--detector yolox`、`--camera vggt` 不可用；默认推理需要 `sam-3d-body`
- `FlowHMR/third_party/pi4_camera/` 由 `FlowHMR/tools/setup_pi4_camera.py` 现场生成

## 提交规范

- Conventional Commits，简体中文：`feat:` / `fix:` / `docs:` / `chore:` 等
- 提交前用 `git status` 确认变更范围；权重、产物、`.venv` 不应出现在待提交列表

## 许可证

上游代码 Apache-2.0；**模型权重仅限非商业用途**（FlowHMR Model Weights License），SMPL-H 亦受 Max Planck 非商业研究许可约束。商业使用需单独授权。
