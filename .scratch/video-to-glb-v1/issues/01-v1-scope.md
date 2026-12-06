# v1 范围与交付边界

Type: grilling
Status: resolved
Blocked by: （无）

## Question

v1 的终点形态、使用者、GLB 产物、多人策略、前端范围、输入约束、验收标准、资源获取方式与技术选型分别是什么？（charting 阶段两轮 grilling 的结论记录）

## Answer

用户在本轮 wayfinder 中逐项确认：

- **终点形态**：规格 + 实现。本 effort 直接产出可运行的 v1，不是只交规格。
- **使用者与部署**：本机自用（浏览器访问本机端口；无账号、无并发、无公网）。
- **GLB 产物**：SMPL-H 52 关节骨架 + 中性体型蒙皮网格 + 30fps 动画；glTF 2.0 二进制；米制、Y-up；可直接进 Blender/Unity/UE；不做骨骼重定向。
- **多人视频**：自动选最长/最大轨迹；不做手动选人。
- **前端范围**：上传 + 分阶段进度 + 完成下载 + 最近任务列表 + 浏览器内 three.js 预览 GLB；不做参数面板（固定默认参数）。
- **输入约束**：mp4/mov 为主，≤30 秒（900 帧 @30fps），单文件 ≤500MB；worker 统一转 30fps。
- **验收标准**：`FlowHMR/assets/example/example.mp4` 端到端跑通；下载的 GLB 可在 Blender 打开且动画正常播放；不设物理质量硬指标。
- **资源获取**：不依赖用户的 HF / MANO 账号；使用公开镜像与替代渠道获取权重，许可风险记入文档。
- **技术选型（第二轮）**：Rust axum HTTP API + Python 常驻 worker（stdio JSON-lines；v1 不做 CLI、不做 rust-embed 内嵌前端）；SQLite（sqlx）存 Run 状态 + 前端轮询；GLB 由 worker 内纯 Python 生成；前端 Vite + React + TS + Tailwind + TanStack Query + three.js；测试含 Playwright；推理运行时放 gitignored `engine/`，`FlowHMR/` 保持只读。
- **复用上次备份**：是。`.prewipe-backup` 的 ADR、术语表、LOCAL_SETUP 环境配方、BVH 工具作为本轮基线。
- **相机后端（用户未答复 Q8，按推荐采纳）**：实现支持 pi4 / vggt / simplevo / static；默认「Pi4 权重就绪 → pi4，否则 simplevo，否则 static」；v1 验收使用当时可用后端；Pi4 与 SMPL-H 渠道由资源渠道研究工单解决。
