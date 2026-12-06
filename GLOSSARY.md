# mocap_studio

私有、本机的视频动捕生产线：把一段普通视频变成可直接使用的三维人体动作（SMPL-H），并以文件产物交付。

## Language

**Run**（运行）:
一个视频走完整条流水线、产出一份产物目录的过程。
_Avoid_: job, task, inference, 一次推理

**Stage**（阶段）:
Run 中一个可观测、可独立播报进度的步骤。v1 固定为 `detection / camera / feature_extract / generation / glb_export` 五个；上游引擎里的 `preprocess` / `sam_extract` 从不发射，不算 Stage。
_Avoid_: step, phase, stage-of-work

**Artifact**（产物）:
一次 Run 的单个输出文件。v1 的交付产物是 GLB；npz 是中间产物，不是交付物。
_Avoid_: result file, output, 结果文件

**Library**（产物库）:
所有 Run 的集合，可在网页里浏览、重新下载、删除。
_Avoid_: history, gallery, 历史记录

**Shell**（外壳）:
承载 HTTP API、Run 状态、队列与 worker 监督的那一层（Rust 实现），不含任何推理逻辑。
_Avoid_: backend, server, 后端

**Worker**（工作者）:
承载推理的 Python 进程，启动时加载一次 Engine，一次只处理一个 Run，通过 stdio JSON-lines 协议与 Shell 通信。
_Avoid_: engine process, 推理服务

**Engine**（推理引擎）:
provision 到 `engine/` 的上游 FlowHMR 运行时（源码 + 子模块 + 权重 + Python 环境），由 Worker 在进程内调用。
_Avoid_: model, runtime, flowhmr dir

**Provision**（齐备化）:
把 Engine 与权重安装到本机并逐项校验（sha256、加载冒烟）的过程；产物是 `engine/` 与一份可复现的 `docs/setup.md`。
_Avoid_: install, setup, 环境配置

**Person selection**（选人）:
多人视频中指定「重建哪一个人」的那一步。v1 固定自动选择：取最长/最大的轨迹，不提供手动交互。
_Avoid_: person pick, 目标选择

**In-place**（原地）:
去掉根节点水平位移、把动作钉在原地的 GLB 导出变体；与之相对的是保留轨迹的 Root motion。v1 只保留导出器参数，不在 UI 暴露。
_Avoid_: 原地模式, static mode

**Skinning**（蒙皮）:
由骨架实时驱动网格变形；GLB 里用 skin + 蒙皮权重表达，而不是把每帧顶点烘焙成形态键。
_Avoid_: rigging, 绑定

**Preview**（预览）:
浏览器内用 three.js 播放一次 Run 的 GLB 产物，用于确认动作是否可用；它不是二次渲染，也不改变产物。
_Avoid_: viewer, 播放器

**Fixture**（验收样本）:
固定输入 + 已知期望输出的一对文件，用来证明流水线仍然正确；它不是 Run 的产物，也不随产物库清理。
_Avoid_: sample, golden file, 测试数据
