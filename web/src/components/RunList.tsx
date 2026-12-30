import { useEffect, useRef, useState } from 'react';
import { glbDownloadUrl } from '../api/client';
import type { RunListResponse, RunSummary } from '../api/types';
import { runErrorMessage } from '../lib/errorMessages';
import { formatLocalTime, formatRunDuration } from '../lib/format';
import {
  STAGE_LABELS,
  hasActiveRun,
  isActiveRun,
  isTerminalRun,
} from '../lib/stages';
import { StatusBadge } from './StatusBadge';

interface RunListProps {
  runs: RunListResponse | undefined;
  isLoading: boolean;
  isError: boolean;
  errorMessage: string | null;
  onRetry: () => void;
  selectedRunId: string | null;
  onSelect: (id: string) => void;
  cancellingId: string | null;
  deletingId: string | null;
  onCancel: (id: string) => void;
  onDelete: (id: string) => void;
}

function progressTone(status: RunSummary['status']): string | undefined {
  if (status === 'succeeded') return 'success';
  if (status === 'failed') return 'danger';
  if (status === 'cancelled') return 'warning';
  return undefined;
}

export function RunList({
  runs,
  isLoading,
  isError,
  errorMessage,
  onRetry,
  selectedRunId,
  onSelect,
  cancellingId,
  deletingId,
  onCancel,
  onDelete,
}: RunListProps) {
  const nowMs = Date.now();
  const [pendingDelete, setPendingDelete] = useState<RunSummary | null>(null);
  const dialogRef = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (pendingDelete && !dialog.open) dialog.showModal();
    if (!pendingDelete && dialog.open) dialog.close();
  }, [pendingDelete]);

  const confirmDelete = () => {
    const run = pendingDelete;
    if (!run) return;
    setPendingDelete(null);
    onDelete(run.id);
  };

  const active = hasActiveRun(runs?.runs);

  return (
    <section
      aria-label="产物库"
      className="flex min-h-0 flex-1 flex-col rounded-xl border border-slate-800 bg-slate-900/70 shadow-lg shadow-slate-950/30"
    >
      <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 px-4 py-3">
        <div className="flex items-baseline gap-2">
          <h2 className="text-sm font-semibold text-slate-100">产物库</h2>
          {runs ? <span className="text-xs text-slate-400">共 {runs.total} 个</span> : null}
        </div>
        {active ? (
          <span className="inline-flex items-center gap-1.5 text-xs text-cyan-300">
            <span aria-hidden="true" className="h-1.5 w-1.5 animate-pulse rounded-full bg-cyan-300" />
            自动刷新中
          </span>
        ) : null}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {isLoading ? (
          <div role="status" className="space-y-3">
            <p className="text-sm text-slate-400">正在加载任务列表…</p>
            {[0, 1, 2].map((item) => (
              <div key={item} className="animate-pulse rounded-lg border border-slate-800/70 p-3">
                <div className="h-4 w-2/3 rounded bg-slate-800" />
                <div className="mt-3 h-1.5 w-full rounded bg-slate-800" />
                <div className="mt-3 h-3 w-1/2 rounded bg-slate-800" />
              </div>
            ))}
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
        ) : !runs || runs.runs.length === 0 ? (
          <div className="flex h-full min-h-40 flex-col items-center justify-center px-4 text-center text-sm text-slate-400">
            <p>还没有任务，上传一段视频开始转换。</p>
          </div>
        ) : (
          <ul className="space-y-2.5">
            {runs.runs.map((run) => {
              const selected = run.id === selectedRunId;
              const cancelling = run.cancel_requested || cancellingId === run.id;
              const deleting = deletingId === run.id;
              const activeRun = isActiveRun(run.status);
              const terminalRun = isTerminalRun(run.status);
              const stageLabel = run.stage ? STAGE_LABELS[run.stage] : '等待调度';

              return (
                <li
                  key={run.id}
                  className={`rounded-lg border p-3 transition ${
                    selected
                      ? 'border-cyan-400/60 bg-cyan-400/5 shadow-md shadow-cyan-950/30'
                      : 'border-slate-800 bg-slate-950/40 hover:border-slate-700'
                  }`}
                >
                  <button
                    type="button"
                    aria-pressed={selected}
                    onClick={() => onSelect(run.id)}
                    className="block w-full min-w-0 space-y-2 text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/70"
                  >
                    <span className="flex items-start justify-between gap-2">
                      <span
                        title={run.filename}
                        className="min-w-0 truncate text-sm font-medium text-slate-100"
                      >
                        {run.filename}
                      </span>
                      <StatusBadge status={run.status} cancelRequested={run.cancel_requested} />
                    </span>

                    <span className="block space-y-1.5">
                      <span className="flex items-center justify-between gap-2 text-xs text-slate-400">
                        <span>阶段：{stageLabel}</span>
                        <span className="tabular-nums text-slate-300">{run.progress}%</span>
                      </span>
                      <progress
                        className="mocap-progress h-1.5"
                        max={100}
                        value={run.progress}
                        data-tone={progressTone(run.status)}
                        aria-label={`${run.filename} 总进度`}
                      />
                    </span>

                    <span className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[11px] text-slate-400">
                      <span>创建于 {formatLocalTime(run.created_at)}</span>
                      <span>耗时：{formatRunDuration(run, nowMs)}</span>
                    </span>

                    {run.status === 'failed' && run.error ? (
                      <span className="block text-xs text-rose-300">
                        {runErrorMessage(run.error.code)}
                      </span>
                    ) : null}
                  </button>

                  <div className="mt-2.5 flex flex-wrap items-center gap-2 border-t border-slate-800/70 pt-2.5">
                    {activeRun ? (
                      <button
                        type="button"
                        disabled={cancelling}
                        onClick={() => onCancel(run.id)}
                        aria-label={`取消任务 ${run.filename}`}
                        className="rounded-md border border-amber-400/40 bg-amber-400/10 px-2.5 py-1 text-xs font-medium text-amber-100 transition hover:bg-amber-400/20 disabled:cursor-not-allowed disabled:border-slate-700 disabled:bg-slate-800 disabled:text-slate-400"
                      >
                        {cancelling ? '取消中…' : '取消'}
                      </button>
                    ) : null}

                    {run.status === 'succeeded' && run.artifacts.glb.available ? (
                      <a
                        href={glbDownloadUrl(run.id)}
                        download={`${run.video_stem}_flowhmr.glb`}
                        aria-label={`下载 GLB：${run.video_stem}_flowhmr.glb`}
                        className="rounded-md border border-cyan-400/40 bg-cyan-400/10 px-2.5 py-1 text-xs font-medium text-cyan-100 transition hover:bg-cyan-400/20"
                      >
                        下载 GLB
                      </a>
                    ) : null}

                    {terminalRun ? (
                      <button
                        type="button"
                        disabled={deleting}
                        onClick={() => setPendingDelete(run)}
                        aria-label={`删除任务 ${run.filename}`}
                        className="rounded-md border border-slate-700 px-2.5 py-1 text-xs font-medium text-slate-300 transition hover:border-rose-400/50 hover:bg-rose-500/10 hover:text-rose-200 disabled:cursor-not-allowed disabled:opacity-60"
                      >
                        {deleting ? '删除中…' : '删除'}
                      </button>
                    ) : null}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <dialog
        ref={dialogRef}
        aria-labelledby="delete-dialog-title"
        onClose={() => setPendingDelete(null)}
        className="confirm-dialog m-auto w-[calc(100%-2rem)] max-w-sm rounded-xl border border-slate-700 bg-slate-900 p-5 text-slate-100 shadow-2xl"
      >
        <form method="dialog" className="space-y-4">
          <div>
            <h3 id="delete-dialog-title" className="text-base font-semibold text-slate-50">
              确认删除任务？
            </h3>
            <p className="mt-2 break-words text-sm text-slate-300">
              将删除“{pendingDelete?.filename}”的输入视频与全部产物，此操作无法恢复。
            </p>
          </div>
          <div className="flex justify-end gap-2">
            <button
              value="cancel"
              className="rounded-md border border-slate-700 px-3 py-1.5 text-sm text-slate-200 transition hover:bg-slate-800"
            >
              取消
            </button>
            <button
              type="button"
              onClick={confirmDelete}
              className="rounded-md bg-rose-500 px-3 py-1.5 text-sm font-medium text-white transition hover:bg-rose-400"
            >
              确认删除
            </button>
          </div>
        </form>
      </dialog>
    </section>
  );
}
