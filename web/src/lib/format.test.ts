import { describe, expect, it } from 'vitest';
import {
  formatDurationMs,
  formatFileSize,
  formatFrameInfo,
  formatLocalTime,
  formatRunDuration,
} from './format';

describe('时间与耗时展示', () => {
  it('将 RFC 3339 UTC 时间转为本地时间', () => {
    const local = new Date(2026, 11, 5, 15, 36, 52);
    expect(formatLocalTime(local.toISOString())).toBe('2026-12-05 15:36:52');
    expect(formatLocalTime(null)).toBe('—');
    expect(formatLocalTime('not-a-date')).toBe('—');
  });

  it('按可读中文格式展示时延', () => {
    expect(formatDurationMs(45231)).toBe('45.2 秒');
    expect(formatDurationMs(22000)).toBe('22 秒');
    expect(formatDurationMs(500)).toBe('0.5 秒');
    expect(formatDurationMs(0)).toBe('0 秒');
    expect(formatDurationMs(90000)).toBe('1 分 30 秒');
    expect(formatDurationMs(3600000)).toBe('1 小时 0 分 0 秒');
    expect(formatDurationMs(null)).toBe('—');
    expect(formatDurationMs(-1)).toBe('—');
  });

  it('Run 耗时优先使用 duration_ms，运行中显示已运行时间', () => {
    const startedAt = '2026-12-05T15:38:06.100Z';
    const now = Date.parse(startedAt) + 12500;

    expect(
      formatRunDuration(
        { status: 'succeeded', duration_ms: 45231, started_at: startedAt },
        now,
      ),
    ).toBe('45.2 秒');
    expect(
      formatRunDuration({ status: 'running', duration_ms: null, started_at: startedAt }, now),
    ).toBe('12.5 秒');
    expect(
      formatRunDuration({ status: 'queued', duration_ms: null, started_at: null }, now),
    ).toBe('排队中');
    expect(
      formatRunDuration({ status: 'failed', duration_ms: null, started_at: startedAt }, now),
    ).toBe('—');
  });

  it('格式化文件大小', () => {
    expect(formatFileSize(0)).toBe('0 B');
    expect(formatFileSize(512)).toBe('512 B');
    expect(formatFileSize(1024)).toBe('1.0 KB');
    expect(formatFileSize(539888)).toBe('527.2 KB');
    expect(formatFileSize(1245600)).toBe('1.2 MB');
    expect(formatFileSize(null)).toBe('—');
  });

  it('格式化帧数与帧率', () => {
    expect(formatFrameInfo(151, 30)).toBe('151 帧 · 30 fps');
    expect(formatFrameInfo(null, 30)).toBe('—');
  });
});
