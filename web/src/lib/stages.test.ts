import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import type { RunDetail, RunStatus, Stage, StageName } from '../api/types';
import {
  STAGE_LABELS,
  STAGE_ORDER,
  STAGE_STATUS_LABELS,
  RUN_STATUS_LABELS,
  computeRunProgress,
  isActiveRun,
  isTerminalRun,
  runStatusLabel,
} from './stages';

function loadFixture<T>(name: string): T {
  const url = new URL(`../../../docs/spec/fixtures/${name}`, import.meta.url);
  return JSON.parse(readFileSync(url, 'utf8')) as T;
}

describe('Stage 模型', () => {
  it('使用契约固定顺序与中文标签', () => {
    expect(STAGE_ORDER).toEqual([
      'detection',
      'camera',
      'feature_extract',
      'generation',
      'glb_export',
    ]);
    expect(STAGE_LABELS).toEqual({
      detection: '人物检测',
      camera: '相机估计',
      feature_extract: '特征提取',
      generation: '动作生成',
      glb_export: 'GLB 导出',
    });
    expect(STAGE_STATUS_LABELS).toEqual({
      pending: '等待中',
      running: '进行中',
      completed: '已完成',
      failed: '失败',
      cancelled: '已取消',
    });
  });

  it('按 floor(sum(progress) / 5) 计算总进度', () => {
    const stages = [100, 100, 100, 100, 0].map((progress) => ({ progress }));
    expect(computeRunProgress(stages as Pick<Stage, 'status' | 'progress'>[])).toBe(80);

    const rounded = [100, 100, 100, 33, 0].map((progress) => ({ progress }));
    expect(computeRunProgress(rounded as Pick<Stage, 'status' | 'progress'>[])).toBe(66);
  });

  it('对契约 fixtures 计算出一致的总进度', () => {
    const running = loadFixture<RunDetail>('run-detail-running.json');
    const failed = loadFixture<RunDetail>('run-detail-failed.json');
    const succeeded = loadFixture<RunDetail>('run-detail-succeeded.json');

    expect(computeRunProgress(running.stages, running.status)).toBe(70);
    expect(computeRunProgress(failed.stages, failed.status)).toBe(70);
    expect(computeRunProgress(succeeded.stages, succeeded.status)).toBe(100);
  });

  it('succeeded 恒为 100', () => {
    const stages = [0, 0, 0, 0, 0].map((progress) => ({ progress }));
    expect(computeRunProgress(stages as Pick<Stage, 'status' | 'progress'>[], 'succeeded')).toBe(100);
  });
});

describe('Run 状态', () => {
  it('映射中文状态标签', () => {
    expect(RUN_STATUS_LABELS).toEqual({
      queued: '排队中',
      running: '运行中',
      succeeded: '已完成',
      failed: '失败',
      cancelled: '已取消',
    } satisfies Record<RunStatus, string>);
  });

  it('运行中且已请求取消时显示取消中', () => {
    expect(runStatusLabel('running', true)).toBe('取消中…');
    expect(runStatusLabel('running', false)).toBe('运行中');
    expect(runStatusLabel('cancelled', false)).toBe('已取消');
    expect(runStatusLabel('queued', false)).toBe('排队中');
  });

  it('区分活动与终态', () => {
    expect(isActiveRun('queued')).toBe(true);
    expect(isActiveRun('running')).toBe(true);
    expect(isTerminalRun('succeeded')).toBe(true);
    expect(isTerminalRun('failed')).toBe(true);
    expect(isTerminalRun('cancelled')).toBe(true);
    expect(isTerminalRun('running' as RunStatus)).toBe(false);
  });

  it('StageName 列表与顺序一致', () => {
    expect(new Set<StageName>(STAGE_ORDER).size).toBe(5);
  });
});
