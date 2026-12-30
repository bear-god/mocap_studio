import type { RunStatus } from '../api/types';

function pad2(value: number): string {
  return String(value).padStart(2, '0');
}

export function formatLocalTime(value: string | null | undefined): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(
    date.getHours(),
  )}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`;
}

export function formatDurationMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms) || ms < 0) return '—';
  if (ms < 60_000) {
    const fixed = (ms / 1000).toFixed(1);
    return `${fixed.endsWith('.0') ? fixed.slice(0, -2) : fixed} 秒`;
  }
  const hours = Math.floor(ms / 3_600_000);
  const minutes = Math.floor((ms % 3_600_000) / 60_000);
  const seconds = Math.floor((ms % 60_000) / 1000);
  if (hours > 0) return `${hours} 小时 ${minutes} 分 ${seconds} 秒`;
  return `${minutes} 分 ${seconds} 秒`;
}

export function formatRunDuration(
  run: { status: RunStatus; duration_ms: number | null; started_at: string | null },
  nowMs: number = Date.now(),
): string {
  if (run.duration_ms !== null && run.duration_ms !== undefined) {
    return formatDurationMs(run.duration_ms);
  }
  if (run.status === 'queued') return '排队中';
  if (run.status === 'running' && run.started_at) {
    const started = Date.parse(run.started_at);
    if (Number.isNaN(started)) return '—';
    return formatDurationMs(Math.max(0, nowMs - started));
  }
  return '—';
}

export function formatFileSize(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = bytes / 1024;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  return `${value.toFixed(1)} ${units[unitIndex]}`;
}

export function formatFrameInfo(numFrames: number | null, fps: number | null): string {
  if (numFrames === null || numFrames === undefined) return '—';
  if (fps === null || fps === undefined) return `${numFrames} 帧`;
  return `${numFrames} 帧 · ${fps} fps`;
}
