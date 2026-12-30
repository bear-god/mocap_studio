import { glbDownloadUrl } from '../api/client';
import type { RunDetail as RunDetailData } from '../api/types';
import { httpErrorMessage, runErrorMessage } from '../lib/errorMessages';
import {
  formatFileSize,
  formatFrameInfo,
  formatLocalTime,
  formatRunDuration,
} from '../lib/format';
import { isActiveRun } from '../lib/stages';
import { PreviewCanvas } from './PreviewCanvas';
import { StageProgress } from './StageProgress';
import { StatusBadge } from './StatusBadge';

interface RunDetailProps {
  runId: string | null;
  run: RunDetailData | undefined;
  isLoading: boolean;
  isError: boolean;
  errorMessage: string | null;
  onRetry: () => void;
  cancelling: boolean;
  onCancel: (id: string) => void;
}

interface InfoItem {
  label: string;
  value: string;
  title?: string;
}

function previewPlaceholder(run: RunDetailData): string {
  if (run.status === 'failed') return 'Run 失败，暂无可用预览';
  if (run.status === 'cancelled') return 'Run 已取消，暂无可用预览';
  if (run.status === 'succeeded') return httpErrorMessage('artifact_not_ready');
  return 'Run 完成后可在此预览 GLB 动作';
}

export function RunDetail({
  runId,
  run,
  isLoading,
  isError,
  errorMessage,
  onRetry,
  cancelling,
  onCancel,
}: RunDetailProps) {
  return (
    <section
      aria-label="Run 详情"
      className="flex min-h-0 flex-col overflow-hidden rounded-xl border border-slate-800 bg-slate-900/70 shadow-lg shadow-slate-950/30"
    >
      <div className="border-b border-slate-800/80 px-4 py-3">
        <h2 className="text-sm font-semibold text-slate-100">Run 详情</h2>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-4">
        {!runId ? (
          <div className="flex h-full min-h-60 flex-col items-center justify-center gap-2 px-4 text-center text-sm text-slate-400">
            <p>从产物库选择 Run，或上传新视频开始转换。</p>
            <p className="text-xs text-slate-500">阶段进度、GLB 预览与下载会显示在这里。</p>
          </div>
        ) : isLoading ? (
          <div role="status" className="space-y-3">
            <p className="text-sm text-slate-400">正在加载 Run 详情…</p>
            <div className="h-6 w-1/2 animate-pulse rounded bg-slate-800" />
            <div className="h-20 w-full animate-pulse rounded-lg bg-slate-800/70" />
            <div className="h-40 w-full animate-pulse rounded-lg bg-slate-800/70" />
          </div>
        ) : isError ? (
          <div
            role="alert"
            className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-sm text-rose-100"
          >
            <p className="font-medium">{errorMessage}</p>
            <button
              type="button"
              onClick={onRetry}
              className="mt-2 rounded-md border border-rose-400/40 px-2.5 py-1 text-xs text-rose-100 transition hover:bg-rose-500/20"
            >
              重试
            </button>
          </div>
        ) : run ? (
          <div className="space-y-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <h3 title={run.filename} className="truncate text-lg font-semibold text-slate-50">
                  {run.filename}
                </h3>
                <p className="mt-1 truncate font-mono text-[11px] text-slate-500">{run.id}</p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge status={run.status} cancelRequested={run.cancel_requested} />
                {isActiveRun(run.status) ? (
                  <button
                    type="button"
                    disabled={cancelling || run.cancel_requested}
                    onClick={() => onCancel(run.id)}
                    aria-label={`取消 Run ${run.filename}`}
                    className="rounded-lg border border-amber-400/40 bg-amber-400/10 px-3 py-1.5 text-sm font-medium text-amber-100 transition hover:bg-amber-400/20 disabled:cursor-not-allowed disabled:border-slate-700 disabled:bg-slate-800 disabled:text-slate-400"
                  >
                    {cancelling || run.cancel_requested ? '取消中…' : '取消 Run'}
                  </button>
                ) : null}
                {run.status === 'succeeded' && run.artifacts.glb.available ? (
                  <a
                    href={glbDownloadUrl(run.id)}
                    download={`${run.video_stem}_flowhmr.glb`}
                    aria-label={`下载 GLB：${run.video_stem}_flowhmr.glb`}
                    className="rounded-lg bg-cyan-500 px-3 py-1.5 text-sm font-medium text-slate-950 transition hover:bg-cyan-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-300"
                  >
                    下载 GLB
                  </a>
                ) : null}
              </div>
            </div>

            {run.status === 'failed' ? (
              <div
                role="alert"
                className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2.5 text-sm text-rose-100"
              >
                <p className="font-medium">{runErrorMessage(run.error?.code)}</p>
                {run.error?.message ? (
                  <details className="mt-1.5 text-xs text-rose-200/80">
                    <summary className="cursor-pointer select-none">详情/排障</summary>
                    <pre className="mt-1 whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed">
                      {run.error.message}
                    </pre>
                  </details>
                ) : null}
              </div>
            ) : null}

            {run.status === 'cancelled' ? (
              <p className="rounded-lg border border-slate-700 bg-slate-900/60 px-3 py-2 text-sm text-slate-300">
                Run 已取消，未生成产物。
              </p>
            ) : null}

            <section aria-label="输入视频信息" className="space-y-2">
              <h3 className="text-sm font-semibold text-slate-100">输入视频信息</h3>
              <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-4">
                {(
                  [
                    { label: '文件名', value: run.filename, title: run.filename },
                    { label: '创建时间', value: formatLocalTime(run.created_at) },
                    { label: '开始时间', value: formatLocalTime(run.started_at) },
                    { label: '结束时间', value: formatLocalTime(run.finished_at) },
                    { label: '耗时', value: formatRunDuration(run) },
                    { label: '帧数与帧率', value: formatFrameInfo(run.num_frames, run.fps) },
                    { label: '相机后端', value: run.camera_backend ?? '—' },
                  ] satisfies InfoItem[]
                ).map((item) => (
                  <div
                    key={item.label}
                    className="rounded-md border border-slate-800/70 bg-slate-950/40 px-2.5 py-1.5"
                  >
                    <dt className="text-[11px] text-slate-400">{item.label}</dt>
                    <dd
                      title={item.title}
                      className="mt-0.5 truncate text-xs font-medium text-slate-100"
                    >
                      {item.value}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>

            <StageProgress run={run} />

            <section aria-labelledby="preview-heading" className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <h3 id="preview-heading" className="text-sm font-semibold text-slate-100">
                  预览
                </h3>
                {run.status === 'succeeded' && run.artifacts.glb.available ? (
                  <span className="text-xs text-slate-400">
                    GLB · {formatFileSize(run.artifacts.glb.size_bytes)}
                  </span>
                ) : null}
              </div>
              {run.status === 'succeeded' && run.artifacts.glb.available ? (
                <PreviewCanvas key={run.id} runId={run.id} />
              ) : (
                <div className="flex h-28 items-center justify-center rounded-lg border border-dashed border-slate-800 bg-slate-950/40 px-4 text-center text-sm text-slate-400">
                  {previewPlaceholder(run)}
                </div>
              )}
            </section>
          </div>
        ) : (
          <div className="px-4 py-8 text-center text-sm text-slate-400">暂无 Run 详情。</div>
        )}
      </div>
    </section>
  );
}
