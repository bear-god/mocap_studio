import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type { RunDetail } from '../src/api/types';

const REPO_ROOT = path.resolve(fileURLToPath(new URL('../..', import.meta.url)));
const ARTIFACT_DIR = path.resolve(
  process.env.MOCAP_ACCEPTANCE_DIR ?? path.join(REPO_ROOT, 'output', 'acceptance'),
);
const EXAMPLE_VIDEO = path.resolve(
  process.env.MOCAP_EXAMPLE_VIDEO ??
    path.join(REPO_ROOT, 'engine', 'flowhmr', 'assets', 'example', 'example.mp4'),
);
const DOWNLOAD_PATH = path.join(ARTIFACT_DIR, 'example_flowhmr.glb');

const STAGES = [
  { name: 'detection', label: '人物检测' },
  { name: 'camera', label: '相机估计' },
  { name: 'feature_extract', label: '特征提取' },
  { name: 'generation', label: '动作生成' },
  { name: 'glb_export', label: 'GLB 导出' },
] as const;

const ALLOWED_BACKENDS = ['pi4', 'vggt', 'simplevo', 'static'] as const;

interface ConsoleTracker {
  errors: string[];
  pageErrors: string[];
}

interface StageObservation {
  name: string;
  status: string;
  progress: number;
}

interface SnapshotEntry {
  at_ms: number;
  status: string;
  progress: number;
  stage: string | null;
  stages: StageObservation[];
}

function trackConsole(page: Page): ConsoleTracker {
  const tracker: ConsoleTracker = { errors: [], pageErrors: [] };
  page.on('console', (message) => {
    if (message.type() === 'error') tracker.errors.push(message.text());
  });
  page.on('pageerror', (error) => tracker.pageErrors.push(error.message));
  return tracker;
}

function unexpectedConsoleErrors(errors: string[]): string[] {
  return errors.filter((text) => !text.startsWith('Failed to load resource'));
}

test('真实 Shell 与 Worker：上传 example.mp4、五阶段进度、three.js 预览与 GLB 下载', async ({
  page,
  request,
}) => {
  test.setTimeout(300_000);
  mkdirSync(ARTIFACT_DIR, { recursive: true });
  const tracker = trackConsole(page);

  const detailResponses: Array<Promise<{ at: number; run: RunDetail } | null>> = [];
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (
      response.request().method() === 'GET' &&
      /^\/api\/runs\/[0-9a-f-]{36}$/.test(url.pathname) &&
      response.status() === 200
    ) {
      const at = Date.now();
      detailResponses.push(
        response
          .json()
          .then((body) => ({ at, run: body as RunDetail }))
          .catch(() => null),
      );
    }
  });

  const healthResponse = await request.get('/api/health');
  expect(healthResponse.ok()).toBe(true);
  const health = (await healthResponse.json()) as {
    status: string;
    worker: { state: string; camera_backend: string | null; device: string | null };
  };
  expect(health.status).toBe('ok');
  expect(health.worker.state).toBe('ready');
  const cameraBackend = health.worker.camera_backend ?? '';
  expect(ALLOWED_BACKENDS).toContain(cameraBackend);

  await page.goto('/');
  const uploadSection = page.getByRole('region', { name: '上传视频' });
  const library = page.getByRole('region', { name: '产物库' });
  const detail = page.getByRole('region', { name: 'Run 详情' });

  await expect(page.getByRole('heading', { name: '视频动作捕捉' })).toBeVisible();
  await expect(page.getByText('服务正常')).toBeVisible();
  await expect(page.getByLabel('选择视频文件')).toBeEnabled();
  await uploadSection.screenshot({ path: path.join(ARTIFACT_DIR, 'web-idle-upload.png') });

  const uploadResponsePromise = page.waitForResponse(
    (response) =>
      response.url().endsWith('/api/runs') &&
      response.request().method() === 'POST' &&
      response.status() === 201,
    { timeout: 120_000 },
  );
  const uploadStartedAt = Date.now();
  await page.getByLabel('选择视频文件').setInputFiles(EXAMPLE_VIDEO);
  const uploadResponse = await uploadResponsePromise;
  const uploadCompletedAt = Date.now();
  const created = (await uploadResponse.json()) as RunDetail;
  const runId = created.id;

  expect(created.filename).toBe('example.mp4');
  expect(created.video_stem).toBe('example');
  await expect(detail.getByRole('heading', { name: 'example.mp4' })).toBeVisible();
  await expect(library.locator('li', { hasText: 'example.mp4' })).toBeVisible();
  await expect(detail.getByRole('heading', { name: '阶段进度' })).toBeVisible();
  for (const stage of STAGES) {
    await expect(detail.getByText(stage.label, { exact: true })).toBeVisible();
  }

  const startedAt = Date.now();
  await expect(detail.getByText(/运行中|排队中/).first()).toBeVisible({ timeout: 30_000 });
  await uploadSection.screenshot({ path: path.join(ARTIFACT_DIR, 'web-upload-active.png') });

  await expect
    .poll(
      async () => {
        const response = await request.get(`/api/runs/${runId}`);
        if (!response.ok()) return null;
        const run = (await response.json()) as RunDetail;
        return run.status;
      },
      { timeout: 120_000, intervals: [250, 500, 1000] },
    )
    .toMatch(/running|succeeded/);

  await expect(detail.getByText('运行中').first()).toBeVisible({ timeout: 30_000 });
  await expect(detail.getByRole('button', { name: '取消 Run example.mp4' })).toBeVisible();
  await detail.screenshot({ path: path.join(ARTIFACT_DIR, 'web-running.png') });

  const downloadLink = detail.getByRole('link', { name: /下载 GLB/ });
  await expect(downloadLink).toBeVisible({ timeout: 240_000 });
  const finishedAt = Date.now();
  await expect(detail.getByText('总进度 100%')).toBeVisible();
  await expect(detail.getByText('151 帧 · 30 fps')).toBeVisible();
  const cameraItem = detail.locator('dl > div', { hasText: '相机后端' });
  await expect(cameraItem).toContainText(cameraBackend);

  const stageSection = detail.locator('section[aria-label="阶段进度"]');
  await expect(stageSection.locator('li')).toHaveCount(STAGES.length);
  for (const stage of STAGES) {
    const item = stageSection.locator('li', { hasText: stage.label });
    await expect(item.getByText('已完成')).toBeVisible();
    await expect(item.getByRole('progressbar')).toHaveAttribute('value', '100');
  }

  await expect(detail.getByRole('img', { name: 'GLB 动作预览画布' })).toBeVisible();
  await expect(detail.getByText('正在播放：motion · 自动循环')).toBeVisible({
    timeout: 60_000,
  });
  const canvas = detail.locator('canvas');
  expect(await canvas.evaluate((node) => (node as HTMLCanvasElement).width)).toBeGreaterThan(0);
  await page.waitForTimeout(300);
  const previewSection = detail.locator('section[aria-labelledby="preview-heading"]');
  const previewA = await previewSection.screenshot({
    path: path.join(ARTIFACT_DIR, 'web-preview-t0.png'),
  });
  await page.waitForTimeout(700);
  const previewB = await previewSection.screenshot({
    path: path.join(ARTIFACT_DIR, 'web-preview-t1.png'),
  });
  expect(previewA.equals(previewB)).toBe(false);
  await page.screenshot({ path: path.join(ARTIFACT_DIR, 'web-preview.png') });

  const [download] = await Promise.all([
    page.waitForEvent('download', { timeout: 30_000 }),
    downloadLink.click(),
  ]);
  expect(download.suggestedFilename()).toBe('example_flowhmr.glb');
  await download.saveAs(DOWNLOAD_PATH);
  const glbBytes = readFileSync(DOWNLOAD_PATH);
  expect(glbBytes.subarray(0, 4).toString('ascii')).toBe('glTF');
  expect(glbBytes.length).toBeGreaterThan(500_000);

  const finalDetailResponse = await request.get(`/api/runs/${runId}`);
  expect(finalDetailResponse.ok()).toBe(true);
  const finalDetail = (await finalDetailResponse.json()) as RunDetail;
  writeFileSync(
    path.join(ARTIFACT_DIR, 'run-api.json'),
    JSON.stringify(finalDetail, null, 2) + '\n',
    'utf8',
  );

  expect(finalDetail.status).toBe('succeeded');
  expect(finalDetail.error).toBeNull();
  expect(finalDetail.stage).toBe('glb_export');
  expect(finalDetail.progress).toBe(100);
  expect(finalDetail.cancel_requested).toBe(false);
  expect(finalDetail.camera_backend).toBe(cameraBackend);
  expect(health.worker.camera_backend).toBe(finalDetail.camera_backend);
  expect(finalDetail.num_frames).toBe(151);
  expect(finalDetail.fps).toBe(30);
  expect(finalDetail.duration_ms).toBeGreaterThan(0);
  expect(finalDetail.artifacts.glb.available).toBe(true);
  expect(finalDetail.artifacts.glb.size_bytes).toBe(glbBytes.length);
  expect(finalDetail.artifacts.npz.available).toBe(true);
  expect(finalDetail.params).toEqual({
    seed: 0,
    cfg_scale: 1.0,
    steps: 20,
    max_frames: 900,
    detector: 'yolo26m',
    camera: 'auto',
    person_selection: 'auto',
  });
  expect(finalDetail.stages.map((stage) => stage.name)).toEqual(
    STAGES.map((stage) => stage.name),
  );
  for (const stage of finalDetail.stages) {
    expect(stage.status).toBe('completed');
    expect(stage.progress).toBe(100);
    expect(stage.started_at).not.toBeNull();
    expect(stage.finished_at).not.toBeNull();
  }

  const resolvedSnapshots = (await Promise.all(detailResponses)).filter(
    (item): item is { at: number; run: RunDetail } => item !== null && item.run.id === runId,
  );
  const history: SnapshotEntry[] = [];
  let lastSignature = '';
  for (const { at, run: snapshot } of resolvedSnapshots) {
    const signature = JSON.stringify(
      snapshot.stages.map((stage) => [stage.name, stage.status, stage.progress]),
    );
    if (signature === lastSignature) continue;
    lastSignature = signature;
    history.push({
      at_ms: at,
      status: snapshot.status,
      progress: snapshot.progress,
      stage: snapshot.stage,
      stages: snapshot.stages.map((stage) => ({
        name: stage.name,
        status: stage.status,
        progress: stage.progress,
      })),
    });
  }
  expect(resolvedSnapshots.length).toBeGreaterThan(0);
  expect(history.length).toBeGreaterThan(0);
  for (const stage of STAGES) {
    const observed = history.flatMap((entry) =>
      entry.stages.filter((item) => item.name === stage.name),
    );
    expect(observed.length).toBeGreaterThan(0);
    expect(Math.max(...observed.map((item) => item.progress))).toBe(100);
    expect(observed.some((item) => item.status === 'completed')).toBe(true);
  }

  expect(tracker.pageErrors).toEqual([]);
  expect(unexpectedConsoleErrors(tracker.errors)).toEqual([]);

  const summary = {
    run_id: runId,
    filename: finalDetail.filename,
    status: finalDetail.status,
    camera_backend: finalDetail.camera_backend,
    num_frames: finalDetail.num_frames,
    fps: finalDetail.fps,
    duration_ms: finalDetail.duration_ms,
    browser_wall_ms: finishedAt - startedAt,
    upload_ms: uploadCompletedAt - uploadStartedAt,
    artifacts: finalDetail.artifacts,
    download_path: DOWNLOAD_PATH,
    download_bytes: glbBytes.length,
    health,
    preview: {
      animation: 'motion',
      auto_loop: true,
      screenshots_changed: !previewA.equals(previewB),
      screenshots: [
        path.join(ARTIFACT_DIR, 'web-preview-t0.png'),
        path.join(ARTIFACT_DIR, 'web-preview-t1.png'),
      ],
    },
    screenshots: [
      path.join(ARTIFACT_DIR, 'web-idle-upload.png'),
      path.join(ARTIFACT_DIR, 'web-upload-active.png'),
      path.join(ARTIFACT_DIR, 'web-running.png'),
      path.join(ARTIFACT_DIR, 'web-preview.png'),
      path.join(ARTIFACT_DIR, 'web-preview-t0.png'),
      path.join(ARTIFACT_DIR, 'web-preview-t1.png'),
    ],
    observed_detail_snapshots: resolvedSnapshots.length,
    observed_stage_history: history,
  };
  writeFileSync(
    path.join(ARTIFACT_DIR, 'run.json'),
    JSON.stringify(summary, null, 2) + '\n',
    'utf8',
  );
});
