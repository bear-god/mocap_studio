# React 前端

本目录是 mocap_studio 的单屏网页：上传视频创建 Run，查看 Stage 进度与产物库（Library），完成后在浏览器内预览 GLB 并下载 Artifact。

技术栈：Vite、React 18、TypeScript、Tailwind CSS v4、TanStack Query、three.js（`GLTFLoader` + `AnimationMixer` + `OrbitControls`，自动播放并循环）与 Playwright。

## 命令

在 `web/` 目录执行：

```bash
pnpm install
pnpm dev
pnpm build
pnpm preview
pnpm typecheck
pnpm test
pnpm test:e2e
pnpm test:e2e:real
```

- `pnpm dev`：启动 Vite 开发服务器（默认 `http://127.0.0.1:5173`），`/api` 代理到 `http://127.0.0.1:8787`。目标地址可通过 `MOCAP_API_PROXY_TARGET` 覆盖。
- `pnpm build`：先执行 `tsc --noEmit`，再产出 `web/dist`，供 Rust Shell 静态托管。
- `pnpm test`：Vitest 单元测试，覆盖错误码中文文案、上传校验、进度公式、时间与文件大小格式化。
- `pnpm test:e2e`：Playwright 端到端测试。配置会自动启动假 API 服务器（`e2e/fake-api-server.mjs`，监听 `127.0.0.1:8787`）与 Vite 开发服务器（`127.0.0.1:5173`）。
- `pnpm test:e2e:real`：真实 Shell 与 Worker Playwright 用例（`e2e/real-loop.spec.ts`，配置 `playwright.real.config.ts`）。用例假定 Rust 外壳与真实 Worker 已启动，地址由 `MOCAP_E2E_BASE_URL` 指定（默认 `http://127.0.0.1:8787`），上传 `engine/flowhmr/assets/example/example.mp4`，观察五个 Stage 进度、three.js 预览播放与 `example_flowhmr.glb` 下载，并把截图、`run.json` 与下载的 GLB 写入 `MOCAP_ACCEPTANCE_DIR`（默认 `<repo>/output/acceptance`）。该用例由 [`scripts/acceptance.sh`](../scripts/acceptance.sh) 调用。

## 接口与文案

- API 类型与端点按 [`docs/spec/v1-contracts.md`](../docs/spec/v1-contracts.md) 第 3 节实现，集中在 `src/api/types.ts` 与 `src/api/client.ts`。
- 上传使用 `XMLHttpRequest.upload.onprogress` 展示上传进度；Run 列表与详情在有 `queued` / `running` Run 时每秒轮询，终态停止。
- 错误码到简体中文文案的映射位于 `src/lib/errorMessages.ts`，未知错误码回落到 `服务内部错误，请查看日志`。Run 失败的技术信息放在“详情/排障”折叠区。
- `degraded` 或健康检查失败时顶部显示横幅并禁用上传；取消运行中的 Run 后显示“取消中…”并禁用重复取消。
- 产物库仅对终态 Run 提供删除；`409 run_active` 显示“任务正在处理中，请先取消再删除”。

## 端到端测试

假 API 服务器复用 [`docs/spec/fixtures/`](../docs/spec/fixtures/README.md) 的契约样例，并提供仅测试可见的 `/__test/*` 控制端点（重置状态、推进 Run 状态、注入错误），使上传、进度、预览与下载流程可确定地复现。测试内断言页面无 `console.error` 与未捕获异常；预期 4xx/5xx 场景只忽略浏览器自动输出的静态资源加载失败日志。

Playwright 固定为 `1.57.0`（对应 Chromium 1200）。首次运行前安装浏览器：

```bash
pnpm exec playwright install chromium
```

若默认下载源不可达，可指定镜像源后重试：

```bash
PLAYWRIGHT_DOWNLOAD_HOST=https://registry.npmmirror.com/-/binary/playwright \
  pnpm exec playwright install chromium
```

## 目录

```text
web/
├── e2e/                 # Playwright 用例（含真实 Shell 与 Worker real-loop.spec.ts）与假 API 服务器
├── src/
│   ├── api/             # 契约类型、请求客户端与错误解析
│   ├── components/      # 上传、产物库、详情、阶段进度、three.js 预览
│   ├── lib/             # 文案映射、校验、Stage 模型与格式化
│   ├── App.tsx          # 单屏状态与查询编排
│   └── main.tsx
├── index.html
├── playwright.config.ts
├── playwright.real.config.ts
├── vite.config.ts
└── vitest.config.ts
```
