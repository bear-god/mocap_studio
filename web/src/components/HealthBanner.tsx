import type { HealthResponse } from '../api/types';

interface HealthBannerProps {
  health: HealthResponse | undefined;
  isError: boolean;
}

export function HealthBanner({ health, isError }: HealthBannerProps) {
  if (isError) {
    return (
      <div
        role="alert"
        className="border-b border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-100 lg:px-6"
      >
        <div className="mx-auto flex max-w-[1600px] items-start gap-2.5">
          <span aria-hidden="true" className="mt-1 h-2 w-2 shrink-0 rounded-full bg-rose-400" />
          <div>
            <p className="font-semibold">Shell 不可达</p>
            <p className="mt-0.5 text-rose-200/80">
              无法获取服务健康状态，请确认 Shell 已启动。上传功能已暂时禁用。
            </p>
          </div>
        </div>
      </div>
    );
  }

  if (!health || (health.status === 'ok' && health.worker.state === 'ready')) {
    return null;
  }

  const stateText =
    health.worker.state === 'starting'
      ? 'Worker 正在启动并加载模型（约 1–3 分钟），期间无法上传视频。'
      : 'Worker 当前不可用，期间无法上传视频。';

  return (
    <div
      role="alert"
      className="border-b border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-100 lg:px-6"
    >
      <div className="mx-auto flex max-w-[1600px] items-start gap-2.5">
        <span aria-hidden="true" className="mt-1 h-2 w-2 shrink-0 rounded-full bg-amber-400" />
        <div className="min-w-0">
          <p className="font-semibold">推理服务尚未就绪，请稍后重试</p>
          <p className="mt-0.5 text-amber-200/80">{stateText}</p>
          {health.worker.last_error ? (
            <details className="mt-1.5 text-xs text-amber-200/80">
              <summary className="cursor-pointer select-none">错误详情</summary>
              <code className="mt-1 block whitespace-pre-wrap break-words font-mono">
                {health.worker.last_error.code}: {health.worker.last_error.message}
              </code>
            </details>
          ) : null}
        </div>
      </div>
    </div>
  );
}
