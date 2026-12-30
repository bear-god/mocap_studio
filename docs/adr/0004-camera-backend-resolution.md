# 0004 相机后端采用冻结契约解析链

[`docs/spec/v1-contracts.md`](../spec/v1-contracts.md) §1.3 规定 Worker 在 `load` 时按 `pi4` → `simplevo` → `static` 解析相机后端，结果通过 `ready.engine.camera_backend` 上报；地图早期草案包含 `vggt` 分支（权重就绪且 `--camera_interval 10`）。契约冻结后，v1 以契约为唯一事实来源，Worker 与验收按冻结解析链执行。

决定：**相机后端解析顺序固定为 Pi4 权重与代码就绪 → `pi4`，否则 `pycolmap` 可导入 → `simplevo`，否则 `static`。**`vggt` 保留在契约枚举与协议字段中以维持 schema 兼容，不进入 v1 自动解析链。

## 备选方案

- **按地图草案加入 `vggt`**：需要新增权重、采样间隔参数与显存约束，并修改冻结契约与 fixtures，超出 v1 范围。
- **固定 `static`**：实现最简单，但已经就绪的 Pi4 与 SimpleVO 无法自动生效。
- **由用户参数切换后端**：与 §1.2 固定参数和 §12 范围外能力冲突。

## 后果

- 本机 Pi4 权重未落位到 `engine/flowhmr/ckpts/pi4/` 且 Engine venv 无法导入 `pycolmap`，解析结果为 `static`；视频存在明显相机运动时，重建质量会受影响。Pi4 暂存文件位于 `engine/.downloads/pi4/`，执行 `python scripts/provision.py --only pi4-weight` 后才进入解析条件。
- 验收记录必须注明实际解析结果与影响；工单 #12 的验收记录注明本机为 `static`，并记录地图 `vggt` 提及与冻结契约的差异。
- 就绪判定的确切条件见 [`worker/README.md`](../../worker/README.md#相机后端解析条件) 与 [`docs/setup.md`](../setup.md#shell-与-worker-环境变量)。
