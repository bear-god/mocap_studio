# 实现 React 前端：上传、进度、GLB 预览与下载

Type: task
Status: open
Blocked by: 07

## Question

实现 v1 网页：拖拽上传视频、展示 Run 分阶段进度与状态、完成后在浏览器内预览 GLB 动画并下载、查看最近任务列表；技术栈 Vite + React + TS + Tailwind + TanStack Query + three.js，测试用 Playwright。

## Acceptance Criteria

- 新增 `web/`：Vite + React 18 + TypeScript + Tailwind + TanStack Query（轮询 1s）+ three.js（`GLTFLoader` + `AnimationMixer` + `OrbitControls`，自动播放与循环）。
- 页面单屏完成闭环：上传区（拖拽/选择、格式与大小校验、上传进度）→ Run 列表（状态、阶段进度、耗时、操作）→ Run 详情（输入视频信息、GLB 预览画布、下载按钮）→ 历史记录（可重新下载/删除）。
- 错误态：上传失败、转换失败、取消、worker 不可用均有可读中文提示；空状态与加载态完整。
- API 客户端按 07 契约写类型；开发用 Vite proxy 指向 Rust 后端；`pnpm build` 输出 `web/dist` 供 Rust 服务。
- Playwright e2e：mock API（或 fake server）覆盖上传→进度→完成→预览→下载；真实后端链路测试可在工单 11 补。
- `pnpm build` 通过；无 console error；界面为简体中文。

## Notes

- 预览 URL 使用 `GET /api/runs/{id}/preview`（inline GLB）；下载使用 `artifact/glb`。
- 不要做参数面板、手动选人、骨骼/网格切换等 v1 范围外功能。
