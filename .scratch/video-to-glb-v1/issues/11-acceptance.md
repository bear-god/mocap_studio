# v1 端到端验收与交付文档

Type: task
Status: open
Blocked by: 05, 06, 08, 09, 10

## Question

在真实推理运行时与全部组件就位后，完成 v1 的端到端验收：浏览器上传 `assets/example/example.mp4` → 转换 → 预览 → 下载 GLB → Blender 打开动画正常；补齐 README、许可声明与交付说明。

## Acceptance Criteria

- 环境就绪：按 `docs/setup.md` 从零（或从快照）拉起 `engine/` + `server` + `web`；记录实际耗时/显存/下载量。
- 浏览器闭环：上传 example.mp4（约 151 帧）→ 五个阶段进度正确 → 完成后 three.js 预览动画播放 → 下载 `example_flowhmr.glb`。
- GLB 验收：Blender 5.3 无头脚本校验 52 骨骼 / 6890 顶点 / 蒙皮 / 动画名，逐帧误差 < 1e-5 m；人工在 Blender 打开确认动作与网页预览一致、朝向/高度正确；Khronos validator 0 errors。
- Playwright 端到端测试（真实后端）通过，并纳入 `scripts/acceptance.sh`（一条命令跑完关键断言）。
- 文档：根 `README.md`（定位、架构图、快速开始、目录结构、常见问题）、`docs/adr/` 索引更新、许可与模型来源声明（非商业 / AGPL 提醒）、`docs/setup.md` 链接。
- 在 Answer 中贴出验收记录（命令输出摘要、GLB 大小、耗时、截图路径），并明确列出与 v1 目标的差距（如有）。

## Notes

- 相机后端按地图策略选择：`pi4`（若已下载校验）→ `vggt --camera_interval 10` → `simplevo` → `static`；在 Answer 中注明实际使用后端与影响。
- 若 05 中 Pi4 仍缺失，允许 `--static_camera` 或 `simplevo` 完成验收，但必须在 Answer 中说清。
- 验收不通过时不要改验收标准，开新工单说明差距。
