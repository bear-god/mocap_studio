import type { RunStatus, Stage, StageName, StageStatus } from '../api/types';

export const STAGE_ORDER: readonly StageName[] = [
  'detection',
  'camera',
  'feature_extract',
  'generation',
  'glb_export',
];

export const STAGE_LABELS: Record<StageName, string> = {
  detection: '人物检测',
  camera: '相机估计',
  feature_extract: '特征提取',
  generation: '动作生成',
  glb_export: 'GLB 导出',
};

export const STAGE_STATUS_LABELS: Record<StageStatus, string> = {
  pending: '等待中',
  running: '进行中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
};

export const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  queued: '排队中',
  running: '运行中',
  succeeded: '已完成',
  failed: '失败',
  cancelled: '已取消',
};

export function progressTone(status: RunStatus | StageStatus): string | undefined {
  if (status === 'succeeded' || status === 'completed') return 'success';
  if (status === 'failed') return 'danger';
  if (status === 'cancelled') return 'warning';
  return undefined;
}

export function runStatusLabel(status: RunStatus, cancelRequested: boolean): string {
  if (status === 'running' && cancelRequested) return '取消中…';
  return RUN_STATUS_LABELS[status];
}

export function isActiveRun(status: RunStatus): boolean {
  return status === 'queued' || status === 'running';
}

export function isTerminalRun(status: RunStatus): boolean {
  return status === 'succeeded' || status === 'failed' || status === 'cancelled';
}

export function computeRunProgress(
  stages: ReadonlyArray<Pick<Stage, 'progress'>>,
  status?: RunStatus,
): number {
  if (status === 'succeeded') return 100;
  const total = stages.reduce((sum, stage) => sum + stage.progress, 0);
  return Math.max(0, Math.min(100, Math.floor(total / 5)));
}

export function hasActiveRun(
  runs: ReadonlyArray<{ status: RunStatus }> | undefined,
): boolean {
  if (!runs) return false;
  return runs.some((run) => isActiveRun(run.status));
}
