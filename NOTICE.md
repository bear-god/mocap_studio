# 许可与模型来源声明

本仓库原创代码（`server/`、`web/`、`worker/`、`scripts/`、`tests/` 等）按 MIT 许可发布，见 [LICENSE](./LICENSE)。v1 推理链路依赖下列第三方代码与模型数据，各自遵循其上游许可；`scripts/provision.py` 下载的权重只写入本机 `engine/`（gitignored），不进入版本库。

## 模型与权重

| 组件 | 来源 | 许可 | 用途 |
|---|---|---|---|
| FlowHMR 代码 | [flowhmr/flowhmr](https://github.com/flowhmr/flowhmr)，子模块固定 `269e76ca` | Apache-2.0 | 只读上游基线，禁止修改 |
| FlowHMR 权重 | ModelScope `zkwang2001/flowhmr` | FlowHMR Model Weights License（非商业） | 主推理模型 `flowhmr_latest` |
| SAM-3D-Body | ModelScope `facebook/sam-3d-body-dinov3`（官方 gated 的字节一致镜像） | Meta SAM License | 人物特征提取 |
| SMPL-H / MANO `model.npz` | HF 社区镜像 `Tevior/smplh` | SMPL-H / MANO（非商业），禁止再分发 | 网格、骨架与蒙皮权重来源 |
| SMPL 关节回归器 | [GVHMR](https://github.com/zju3dv/GVHMR) 仓库 | GVHMR 仓库许可 | 关节回归 |
| YOLO26m | ModelScope `Ultralytics/YOLO26` | **AGPL-3.0** | 人物检测 |
| Pi4（可选） | HF `yyfz233/Pi4` | **CC-BY-NC-4.0** | 相机估计；v1 本机未落位到 `engine/flowhmr/ckpts/pi4/` |

## 第三方运行时与工具

| 组件 | 许可 | 说明 |
|---|---|---|
| PyTorch 2.5.1+cu118、torchvision | BSD-3-Clause | `engine/.venv` |
| ultralytics | AGPL-3.0 | 与 YOLO26m 检测器一同使用 |
| FlowHMR-Windows | 上游衍生实现 | 仅作适配参考，不进入运行时主路径 |
| Khronos glTF-Validator | Apache-2.0 | 仅验收工具 |
| Blender 5.3 | GPL-3.0 | 仅验收回读与无头渲染工具 |
| 其余 Python / npm / Rust 依赖 | 各自许可证 | 见 `engine/flowhmr/requirements.txt`、`web/pnpm-lock.yaml`、`server/Cargo.lock` |

## 使用范围

- v1 仅限本机个人自用，不对外分发模型权重、GLB 产物（内含 SMPL-H 网格与蒙皮数据）或提供网络服务。
- 任何对外分发或商业使用前，必须完成许可评审，取得 FlowHMR、SMPL-H / MANO、Pi4、SAM 等权利方的授权，或替换受限制组件；YOLO26m 的 AGPL-3.0 义务在分发场景下必须一并满足。
- 权重清单、大小、sha256 与本机下载渠道见 [docs/setup.md](./docs/setup.md)；术语定义见 [GLOSSARY.md](./GLOSSARY.md)。
