import type { RunDetail, Stage, StageName, StageStatus } from '../api/types';
import {
  STAGE_LABELS,
  STAGE_ORDER,
  STAGE_STATUS_LABELS,
} from '../lib/stages';

interface StageProgressProps {
  run: RunDetail;
}

const FALLBACK_STAGE: Omit<Stage, 'name'> = {
  status: 'pending',
  progress: 0,
  message: '',
  started_at: null,
  finished_at: null,
};

const STAGE_STATUS_TONE: Record<StageStatus, string> = {
  pending: 'text-slate-400',
  running: 'text-cyan-200',
  completed: 'text-emerald-300',
  failed: 'text-rose-300',
  cancelled: 'text-amber-200',
};

const STAGE_CARD_TONE: Record<StageStatus, string> = {
  pending: 'border-slate-800/80 bg-slate-950/30',
  running: 'border-cyan-400/40 bg-cyan-400/5',
  completed: 'border-slate-800/80 bg-slate-950/30',
  failed: 'border-rose-400/40 bg-rose-500/5',
  cancelled: 'border-amber-400/30 bg-amber-400/5',
};

function progressTone(status: StageStatus): string | undefined {
  if (status === 'completed') return 'success';
  if (status === 'failed') return 'danger';
  if (status === 'cancelled') return 'warning';
  return undefined;
}

function stageForName(run: RunDetail, name: StageName): Stage {
  return run.stages.find((stage) => stage.name === name) ?? { name, ...FALLBACK_STAGE };
}

export function StageProgress({ run }: StageProgressProps) {
  const overallTone =
    run.status === 'succeeded'
      ? 'success'
      : run.status === 'failed'
        ? 'danger'
        : run.status === 'cancelled'
          ? 'warning'
          : undefined;

  return (
    <section aria-label="阶段进度" className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold text-slate-100">阶段进度</h3>
        <span className="text-xs tabular-nums text-slate-300">总进度 {run.progress}%</span>
      </div>
      <progress
        className="mocap-progress"
        max={100}
        value={run.progress}
        data-tone={overallTone}
        aria-label="任务总进度"
      />

      <ol className="space-y-2">
        {STAGE_ORDER.map((name, index) => {
          const stage = stageForName(run, name);
          const label = STAGE_LABELS[name];
          return (
            <li
              key={name}
              className={`rounded-lg border px-3 py-2 ${STAGE_CARD_TONE[stage.status]}`}
            >
              <div className="flex items-center justify-between gap-3">
                <div className="flex min-w-0 items-center gap-2">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-slate-700 bg-slate-900 text-[11px] tabular-nums text-slate-400">
                    {index + 1}
                  </span>
                  <span className="truncate text-sm font-medium text-slate-100">{label}</span>
                </div>
                <div className="flex shrink-0 items-center gap-2 text-xs">
                  <span className={STAGE_STATUS_TONE[stage.status]}>
                    {STAGE_STATUS_LABELS[stage.status]}
                  </span>
                  <span className="w-9 text-right tabular-nums text-slate-400">
                    {stage.progress}%
                  </span>
                </div>
              </div>
              <progress
                className="mocap-progress mt-1.5 h-1.5"
                max={100}
                value={stage.progress}
                data-tone={progressTone(stage.status)}
                aria-label={`${label}阶段进度`}
              />
              {stage.message ? (
                <p
                  title={stage.message}
                  className="mt-1.5 line-clamp-2 break-words text-[11px] leading-relaxed text-slate-400"
                >
                  {stage.message}
                </p>
              ) : null}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
