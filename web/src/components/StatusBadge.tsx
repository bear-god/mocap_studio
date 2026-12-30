import type { RunStatus } from '../api/types';
import { runStatusLabel } from '../lib/stages';

interface StatusBadgeProps {
  status: RunStatus;
  cancelRequested: boolean;
}

const TONE_CLASSES: Record<RunStatus, string> = {
  queued: 'border-slate-600/60 bg-slate-800/70 text-slate-200',
  running: 'border-cyan-400/30 bg-cyan-400/10 text-cyan-200',
  succeeded: 'border-emerald-400/30 bg-emerald-400/10 text-emerald-200',
  failed: 'border-rose-400/30 bg-rose-400/10 text-rose-200',
  cancelled: 'border-slate-600/60 bg-slate-800/70 text-slate-300',
};

const DOT_CLASSES: Record<RunStatus, string> = {
  queued: 'bg-slate-400',
  running: 'bg-cyan-300',
  succeeded: 'bg-emerald-300',
  failed: 'bg-rose-300',
  cancelled: 'bg-slate-400',
};

export function StatusBadge({ status, cancelRequested }: StatusBadgeProps) {
  const cancelling = status === 'running' && cancelRequested;
  const tone = cancelling
    ? 'border-amber-400/30 bg-amber-400/10 text-amber-200'
    : TONE_CLASSES[status];
  const dot = cancelling ? 'bg-amber-300' : DOT_CLASSES[status];

  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs font-medium ${tone}`}
    >
      <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${dot}`} />
      {runStatusLabel(status, cancelRequested)}
    </span>
  );
}
