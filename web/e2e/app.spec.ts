import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import type { RunDetail, RunSummary } from '../src/api/types';

const CONTROL_BASE = 'http://127.0.0.1:8787';
const RUNNING_ID = '7c9d2e41-5b3a-4c8d-9e1f-2a3b4c5d6e7f';
const FAILED_ID = 'a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d';

interface ConsoleTracker {
  errors: string[];
  pageErrors: string[];
}

interface ServerState {
  healthMode: string;
  order: string[];
  runs: RunSummary[];
  requests: Array<{ method: string; path: string; at: number }>;
}

let tracker: ConsoleTracker;

function trackConsole(page: Page): ConsoleTracker {
  const result: ConsoleTracker = { errors: [], pageErrors: [] };
  page.on('console', (message) => {
    if (message.type() === 'error') result.errors.push(message.text());
  });
  page.on('pageerror', (error) => result.pageErrors.push(error.message));
  return result;
}

function unexpectedConsoleErrors(errors: string[]): string[] {
  return errors.filter((text) => !text.startsWith('Failed to load resource'));
}

function loadFixture<T>(name: string): T {
  const url = new URL(`../../docs/spec/fixtures/${name}`, import.meta.url);
  return JSON.parse(readFileSync(url, 'utf8')) as T;
}

async function control<T = unknown>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${CONTROL_BASE}${path}`, {
    ...init,
    headers: {
      'content-type': 'application/json',
      ...(init?.headers ?? {}),
    },
  });
  if (!response.ok) {
    throw new Error(`control request failed: ${init?.method ?? 'GET'} ${path} -> ${response.status}`);
  }
  return (await response.json()) as T;
}

async function resetServer(options: Record<string, unknown> = {}): Promise<void> {
  await control('/__test/reset', { method: 'POST', body: JSON.stringify(options) });
}

async function configure(options: Record<string, unknown>): Promise<void> {
  await control('/__test/config', { method: 'POST', body: JSON.stringify(options) });
}

async function getServerState(): Promise<ServerState> {
  return control<ServerState>('/__test/state');
}

async function putRun(run: RunDetail): Promise<void> {
  await control(`/__test/runs/${run.id}`, { method: 'PUT', body: JSON.stringify(run) });
}

async function countRequests(method: string, path: string): Promise<number> {
  const state = await getServerState();
  return state.requests.filter((entry) => entry.method === method && entry.path === path).length;
}

function makeRunning(id: string, filename: string, videoStem: string): RunDetail {
  const run = loadFixture<RunDetail>('run-detail-running.json');
  return { ...run, id, filename, video_stem: videoStem };
}

function makeSucceeded(id: string, filename: string, videoStem: string): RunDetail {
  const run = loadFixture<RunDetail>('run-detail-succeeded.json');
  return { ...run, id, filename, video_stem: videoStem, created_at: new Date().toISOString() };
}

function makeCancelled(id: string, filename: string, videoStem: string): RunDetail {
  const running = makeRunning(id, filename, videoStem);
  const finishedAt = new Date().toISOString();
  return {
    ...running,
    status: 'cancelled',
    cancel_requested: true,
    finished_at: finishedAt,
    error: null,
    stages: running.stages.map((stage) =>
      stage.status === 'running'
        ? { ...stage, status: 'cancelled', finished_at: finishedAt }
        : stage,
    ),
  };
}

test.beforeEach(async ({ page }) => {
  tracker = trackConsole(page);
});

test('上传、进度、完成、预览与下载形成完整闭环', async ({ page }) => {
  await resetServer({ empty: true, upload: { mode: 'ok', delayMs: 800 } });
  await page.goto('/');

  const library = page.getByRole('region', { name: '产物库' });
  const detail = page.getByRole('region', { name: 'Run 详情' });

  await expect(page.getByRole('heading', { name: '视频动作捕捉' })).toBeVisible();
  await expect(library.getByText('还没有 Run，上传一段视频开始转换。')).toBeVisible();
  await expect(page.getByLabel('选择视频文件')).toBeEnabled();

  await page.getByLabel('选择视频文件').setInputFiles({
    name: 'example.mp4',
    mimeType: 'video/mp4',
    buffer: Buffer.alloc(8 * 1024 * 1024, 1),
  });

  await expect(page.getByRole('progressbar', { name: '上传进度' })).toBeVisible();
  await expect(
    page.getByRole('status').filter({ hasText: /正在上传 example\.mp4/ }),
  ).toBeVisible();

  await expect.poll(async () => (await getServerState()).order.length).toBe(1);
  const createdState = await getServerState();
  const runId = createdState.order[0];
  expect(createdState.runs[0]?.filename).toBe('example.mp4');
  expect(createdState.runs[0]?.video_stem).toBe('example');

  await expect(page.getByRole('progressbar', { name: '上传进度' })).toHaveCount(0);
  await expect(library.locator('li', { hasText: 'example.mp4' })).toBeVisible();
  await expect(detail.getByRole('heading', { name: 'example.mp4' })).toBeVisible();
  await expect(detail.getByText('排队中').first()).toBeVisible();
  for (const label of ['人物检测', '相机估计', '特征提取', '动作生成', 'GLB 导出']) {
    await expect(detail.getByText(label)).toBeVisible();
  }

  await putRun(makeRunning(runId, 'example.mp4', 'example'));
  await expect(detail.getByText('运行中').first()).toBeVisible();
  await expect(detail.getByText('总进度 70%')).toBeVisible();
  await expect(detail.getByRole('button', { name: '取消 Run example.mp4' })).toBeEnabled();
  await expect(library.getByRole('button', { name: '取消 Run example.mp4' })).toBeVisible();

  const detailBefore = await countRequests('GET', `/api/runs/${runId}`);
  const listBefore = await countRequests('GET', '/api/runs?limit=50');
  await page.waitForTimeout(1300);
  expect(await countRequests('GET', `/api/runs/${runId}`)).toBeGreaterThan(detailBefore);
  expect(await countRequests('GET', '/api/runs?limit=50')).toBeGreaterThan(listBefore);

  await putRun(makeSucceeded(runId, 'example.mp4', 'example'));
  await expect(detail.getByText('已完成').first()).toBeVisible();
  await expect(library.getByText('已完成', { exact: true })).toBeVisible();
  await expect(detail.getByText('总进度 100%')).toBeVisible();
  await expect(detail.getByText('151 帧 · 30 fps')).toBeVisible();
  await expect(detail.getByRole('img', { name: 'GLB 动作预览画布' })).toBeVisible();
  await expect(detail.getByText('正在播放：motion · 自动循环')).toBeVisible({ timeout: 10_000 });

  const downloadLink = detail.getByRole('link', { name: /下载 GLB/ });
  await expect(downloadLink).toBeVisible();
  const [download] = await Promise.all([page.waitForEvent('download'), downloadLink.click()]);
  expect(download.suggestedFilename()).toBe('example_flowhmr.glb');
  const downloadedPath = await download.path();
  expect(downloadedPath).not.toBeNull();
  const glb = readFileSync(downloadedPath as string);
  expect(glb.subarray(0, 4).toString('ascii')).toBe('glTF');

  await page.waitForTimeout(1300);
  const detailStopped = await countRequests('GET', `/api/runs/${runId}`);
  const listStopped = await countRequests('GET', '/api/runs?limit=50');
  await page.waitForTimeout(1300);
  expect(await countRequests('GET', `/api/runs/${runId}`)).toBe(detailStopped);
  expect(await countRequests('GET', '/api/runs?limit=50')).toBe(listStopped);

  expect(tracker.pageErrors).toEqual([]);
  expect(tracker.errors).toEqual([]);
});

test('产物库展示阶段进度、失败文案与取消流程', async ({ page }) => {
  await resetServer();
  await page.goto('/');

  const library = page.getByRole('region', { name: '产物库' });
  const detail = page.getByRole('region', { name: 'Run 详情' });

  await expect(library.getByText('共 3 个')).toBeVisible();
  await expect(library.locator('li', { hasText: 'dance.mp4' })).toBeVisible();
  await expect(library.locator('li', { hasText: 'example.mp4' })).toBeVisible();
  await expect(library.locator('li', { hasText: 'broken.mov' })).toBeVisible();
  await expect(library.getByRole('progressbar', { name: 'dance.mp4 总进度' })).toHaveAttribute(
    'value',
    '70',
  );
  await expect(library.getByText('45.2 秒')).toBeVisible();
  await expect(library.getByText('22 秒')).toBeVisible();
  await expect(library.getByText('转换失败', { exact: true })).toBeVisible();
  await expect(library.getByText('运行中', { exact: true })).toBeVisible();
  await expect(library.getByText('已完成', { exact: true })).toBeVisible();
  await expect(library.getByText('失败', { exact: true })).toBeVisible();

  await library
    .locator('li', { hasText: 'broken.mov' })
    .locator('button[aria-pressed]')
    .click();
  await expect(detail.getByRole('heading', { name: 'broken.mov' })).toBeVisible();
  await expect(detail.getByText('转换失败')).toBeVisible();
  await expect(detail.getByText('总进度 70%')).toBeVisible();
  await expect(detail.getByRole('progressbar', { name: '动作生成阶段进度' })).toHaveAttribute(
    'value',
    '50',
  );
  await detail.getByText('详情/排障').click();
  await expect(detail.getByText('RuntimeError: CUDA out of memory')).toBeVisible();
  await expect(detail.getByRole('link', { name: /下载 GLB/ })).toHaveCount(0);
  await expect(detail.getByText('Run 失败，暂无可用预览')).toBeVisible();

  await library
    .locator('li', { hasText: 'dance.mp4' })
    .locator('button[aria-pressed]')
    .click();
  await expect(detail.getByRole('heading', { name: 'dance.mp4' })).toBeVisible();
  const cancelButton = detail.getByRole('button', { name: '取消 Run dance.mp4' });
  await expect(cancelButton).toBeEnabled();
  await cancelButton.click();
  await expect(cancelButton).toBeDisabled();
  await expect(cancelButton).toHaveText('取消中…');
  await expect(detail.getByText('取消中…').first()).toBeVisible();

  await expect
    .poll(async () => {
      const run = await control<{ cancel_requested: boolean }>(`/__test/runs/${RUNNING_ID}`);
      return run.cancel_requested;
    })
    .toBe(true);
  const listCancelButton = library.getByRole('button', { name: '取消 Run dance.mp4' });
  await expect(listCancelButton).toBeDisabled();
  await expect(listCancelButton).toHaveText('取消中…');

  await putRun(makeCancelled(RUNNING_ID, 'dance.mp4', 'dance'));
  await expect(detail.getByText('已取消').first()).toBeVisible();
  await expect(detail.getByText('Run 已取消，未生成产物。')).toBeVisible();
  await expect(detail.getByRole('button', { name: /取消 Run/ })).toHaveCount(0);
  await expect(detail.getByRole('alert')).toHaveCount(0);

  const cancelledRow = library.locator('li', { hasText: 'dance.mp4' });
  await expect(cancelledRow.getByRole('button', { name: /取消 Run/ })).toHaveCount(0);
  await expect(cancelledRow.getByRole('button', { name: '删除 Run dance.mp4' })).toBeVisible();

  expect(tracker.pageErrors).toEqual([]);
  expect(tracker.errors).toEqual([]);
});

test('产物库支持重新下载、删除终态 Run 并提示 409', async ({ page }) => {
  await resetServer({
    deleteErrors: {
      [FAILED_ID]: { status: 409, code: 'run_active', message: 'Run is still active' },
    },
  });
  await page.goto('/');

  const library = page.getByRole('region', { name: '产物库' });
  const detail = page.getByRole('region', { name: 'Run 详情' });
  await expect(library.getByText('共 3 个')).toBeVisible();

  const runningRow = library.locator('li', { hasText: 'dance.mp4' });
  await expect(runningRow.getByRole('button', { name: '删除 Run dance.mp4' })).toHaveCount(0);
  await expect(runningRow.getByRole('button', { name: '取消 Run dance.mp4' })).toBeVisible();

  const succeededRow = library.locator('li', { hasText: 'example.mp4' });
  const listDownload = succeededRow.getByRole('link', { name: /下载 GLB/ });
  await expect(listDownload).toBeVisible();
  const [download] = await Promise.all([page.waitForEvent('download'), listDownload.click()]);
  expect(download.suggestedFilename()).toBe('example_flowhmr.glb');

  const failedRow = library.locator('li', { hasText: 'broken.mov' });
  await failedRow.getByRole('button', { name: '删除 Run broken.mov' }).click();
  const dialog = page.getByRole('dialog', { name: '确认删除 Run？' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText(/broken\.mov/)).toBeVisible();
  await dialog.getByRole('button', { name: '确认删除' }).click();
  await expect(
    page.getByRole('alert').filter({ hasText: '任务正在处理中，请先取消再删除' }),
  ).toBeVisible();
  await expect(failedRow).toBeVisible();
  await expect(dialog).not.toBeVisible();
  await page.getByRole('button', { name: '关闭' }).click();
  await expect(page.getByRole('alert')).toHaveCount(0);

  await failedRow.locator('button[aria-pressed]').click();
  await expect(detail.getByRole('heading', { name: 'broken.mov' })).toBeVisible();
  await configure({ deleteErrors: {} });
  await failedRow.getByRole('button', { name: '删除 Run broken.mov' }).click();
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: '确认删除' }).click();
  await expect(failedRow).toHaveCount(0);
  await expect(library.getByText('共 2 个')).toBeVisible();
  await expect(detail.getByText('从产物库选择 Run，或上传新视频开始转换。')).toBeVisible();

  await succeededRow.getByRole('button', { name: '删除 Run example.mp4' }).click();
  await dialog.getByRole('button', { name: '确认删除' }).click();
  await expect(succeededRow).toHaveCount(0);
  await expect(library.getByText('共 1 个')).toBeVisible();

  expect(tracker.pageErrors).toEqual([]);
  expect(unexpectedConsoleErrors(tracker.errors)).toEqual([]);
});

test('Worker 降级时显示顶部横幅并禁用上传', async ({ page }) => {
  await resetServer({ health: 'degraded' });
  await page.goto('/');

  const banner = page.getByRole('alert').filter({ hasText: '推理服务尚未就绪，请稍后重试' });
  await expect(banner).toBeVisible();
  await expect(
    banner.getByText('Worker 正在启动并加载模型（约 1–3 分钟），期间无法上传视频。'),
  ).toBeVisible();
  await expect(page.getByLabel('选择视频文件')).toBeDisabled();
  await expect(page.getByRole('button', { name: '选择视频', exact: true })).toBeDisabled();
  await expect(page.getByText('Worker 尚未就绪，暂时无法上传')).toBeVisible();
  await expect(page.getByRole('region', { name: '产物库' }).getByText('共 3 个')).toBeVisible();

  expect(tracker.pageErrors).toEqual([]);
  expect(tracker.errors).toEqual([]);
});

test('健康检查不可用时显示 Shell 不可达并禁用上传', async ({ page }) => {
  await resetServer({ health: 'unreachable' });
  await page.goto('/');

  const banner = page.getByRole('alert').filter({ hasText: 'Shell 不可达' });
  await expect(banner).toBeVisible();
  await expect(page.getByLabel('选择视频文件')).toBeDisabled();
  await expect(page.getByRole('button', { name: '选择视频', exact: true })).toBeDisabled();
  await expect(page.getByRole('region', { name: '产物库' }).getByText('共 3 个')).toBeVisible();

  expect(tracker.pageErrors).toEqual([]);
  expect(unexpectedConsoleErrors(tracker.errors)).toEqual([]);
});

test('上传失败与格式校验显示中文提示，拖拽可上传', async ({ page }) => {
  await resetServer({
    empty: true,
    upload: {
      mode: 'error',
      status: 503,
      code: 'worker_unavailable',
      message: 'Worker is not ready (state=starting)',
    },
  });
  await page.goto('/');

  const uploadSection = page.getByRole('region', { name: '上传视频' });
  const input = page.getByLabel('选择视频文件');
  await expect(input).toBeEnabled();

  await input.setInputFiles({
    name: 'example.mp4',
    mimeType: 'video/mp4',
    buffer: Buffer.alloc(1024, 1),
  });
  await expect(uploadSection.getByRole('alert')).toHaveText('推理服务尚未就绪，请稍后重试');

  await configure({
    upload: {
      mode: 'error',
      status: 413,
      code: 'payload_too_large',
      message: 'Video exceeds the 500 MiB limit',
    },
  });
  await input.setInputFiles({
    name: 'example.mp4',
    mimeType: 'video/mp4',
    buffer: Buffer.alloc(1024, 1),
  });
  await expect(uploadSection.getByRole('alert')).toHaveText('视频超过 500 MB 上限');

  await configure({
    upload: { mode: 'error', status: 500, code: 'brand_new_code', message: 'boom' },
  });
  await input.setInputFiles({
    name: 'example.mp4',
    mimeType: 'video/mp4',
    buffer: Buffer.alloc(1024, 1),
  });
  await expect(uploadSection.getByRole('alert')).toHaveText('服务内部错误，请查看日志');

  await configure({ upload: { mode: 'ok', delayMs: 0 } });
  await input.setInputFiles({
    name: 'clip.avi',
    mimeType: 'video/x-msvideo',
    buffer: Buffer.alloc(1024, 1),
  });
  await expect(uploadSection.getByRole('alert')).toHaveText('只支持 MP4 / MOV 视频');
  expect((await getServerState()).order).toHaveLength(0);

  const dropZone = uploadSection.locator('[aria-disabled]');
  const dataTransfer = await page.evaluateHandle(() => {
    const transfer = new DataTransfer();
    transfer.items.add(new File([new Uint8Array(2048)], 'dropped.mov', { type: 'video/quicktime' }));
    return transfer;
  });
  await dropZone.dispatchEvent('dragenter', { dataTransfer });
  await dropZone.dispatchEvent('drop', { dataTransfer });

  await expect.poll(async () => (await getServerState()).order.length).toBe(1);
  const state = await getServerState();
  expect(state.runs[0]?.filename).toBe('dropped.mov');
  expect(state.runs[0]?.video_stem).toBe('dropped');
  await expect(
    page.getByRole('region', { name: '产物库' }).locator('li', { hasText: 'dropped.mov' }),
  ).toBeVisible();
  await expect(
    page.getByRole('region', { name: 'Run 详情' }).getByRole('heading', { name: 'dropped.mov' }),
  ).toBeVisible();

  expect(tracker.pageErrors).toEqual([]);
  expect(unexpectedConsoleErrors(tracker.errors)).toEqual([]);
});

test('预览产物缺失时显示可读中文提示', async ({ page }) => {
  await resetServer({
    previewError: { status: 500, code: 'artifact_missing', message: 'motion.glb is missing' },
  });
  await page.goto('/');

  const library = page.getByRole('region', { name: '产物库' });
  await library
    .locator('li', { hasText: 'example.mp4' })
    .locator('button[aria-pressed]')
    .click();
  const detail = page.getByRole('region', { name: 'Run 详情' });
  await expect(detail.getByRole('heading', { name: 'example.mp4' })).toBeVisible();
  await expect(detail.getByRole('alert')).toHaveText('产物文件缺失，请重新转换');

  expect(tracker.pageErrors).toEqual([]);
  expect(unexpectedConsoleErrors(tracker.errors)).toEqual([]);
});
