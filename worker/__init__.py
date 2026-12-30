"""mocap_studio Python Worker 包。

- `worker.main`：stdio JSON-lines 协议循环与 stdout 纪律。
- `worker.protocol`：协议常量、命令校验与 Stage 进度规整。
- `worker.engine`：FlowHMR Engine 装载与相机后端解析。
- `worker.runner`：单个 Run 的推理编排与原子产物。
- `worker.glb`：纯 numpy 的 SMPL-H npz 转蒙皮动画 GLB 导出器。
"""

__version__ = "0.1.0"
