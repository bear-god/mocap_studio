import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import {
  cancelRun,
  deleteRun,
  fetchHealth,
  fetchRun,
  fetchRuns,
  uploadVideo,
} from './api/client';
import { describeActionError } from './api/errors';
import type { RunDetail, RunListResponse } from './api/types';
import { HealthBanner } from './components/HealthBanner';
import { RunDetail as RunDetailView } from './components/RunDetail';
import { RunList } from './components/RunList';
import { UploadPanel } from './components/UploadPanel';
import { hasActiveRun, isActiveRun } from './lib/stages';
import { validateVideoFile } from './lib/validation';

interface UploadState {
  uploading: boolean;
  progress: number;
  fileName: string | null;
  errorMessage: string | null;
}

const IDLE_UPLOAD_STATE: UploadState = {
  uploading: false,
  progress: 0,
  fileName: null,
  errorMessage: null,
};

export default function App() {
  const queryClient = useQueryClient();
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [uploadState, setUploadState] = useState<UploadState>(IDLE_UPLOAD_STATE);
  const uploadLockRef = useRef(false);

  const healthQuery = useQuery({
    queryKey: ['health'],
    queryFn: fetchHealth,
    refetchInterval: 5000,
  });

  const health = healthQuery.data;
  const healthLoading = healthQuery.isLoading;
  const healthUnreachable = healthQuery.isError || healthQuery.isRefetchError;
  const healthReady =
    !healthUnreachable && health?.status === 'ok' && health.worker.state === 'ready';

  const runsQuery = useQuery({
    queryKey: ['runs'],
    queryFn: () => fetchRuns(50),
    refetchInterval: (query) => (hasActiveRun(query.state.data?.runs) ? 1000 : false),
  });

  const detailQuery = useQuery({
    queryKey: ['run', selectedRunId],
    queryFn: () => fetchRun(selectedRunId as string),
    enabled: selectedRunId !== null,
    refetchInterval: (query) => {
      const data = query.state.data;
      return data && isActiveRun(data.status) ? 1000 : false;
    },
  });

  const updateRunCaches = (updated: RunDetail) => {
    queryClient.setQueryData(['run', updated.id], updated);
    queryClient.setQueryData<RunListResponse>(['runs'], (current) =>
      current
        ? {
            ...current,
            runs: current.runs.map((run) => (run.id === updated.id ? updated : run)),
          }
        : current,
    );
  };

  const cancelMutation = useMutation({
    mutationFn: (id: string) => cancelRun(id),
    onSuccess: (updated) => {
      setActionError(null);
      updateRunCaches(updated);
      void queryClient.invalidateQueries({ queryKey: ['runs'] });
    },
    onError: (error) => setActionError(describeActionError(error)),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteRun(id),
    onSuccess: (_data, id) => {
      setActionError(null);
      queryClient.removeQueries({ queryKey: ['run', id] });
      queryClient.setQueryData<RunListResponse>(['runs'], (current) =>
        current
          ? {
              ...current,
              runs: current.runs.filter((run) => run.id !== id),
              total: Math.max(0, current.total - 1),
            }
          : current,
      );
      if (selectedRunId === id) setSelectedRunId(null);
      void queryClient.invalidateQueries({ queryKey: ['runs'] });
    },
    onError: (error) => setActionError(describeActionError(error)),
  });

  const cancellingId = cancelMutation.isPending ? (cancelMutation.variables ?? null) : null;
  const deletingId = deleteMutation.isPending ? (deleteMutation.variables ?? null) : null;

  const handleSelectFile = async (file: File) => {
    if (!healthReady || uploadState.uploading || uploadLockRef.current) return;

    const validation = validateVideoFile(file);
    if (!validation.ok) {
      setUploadState({
        uploading: false,
        progress: 0,
        fileName: file.name,
        errorMessage: validation.message,
      });
      return;
    }

    uploadLockRef.current = true;
    setUploadState({
      uploading: true,
      progress: 0,
      fileName: file.name,
      errorMessage: null,
    });

    try {
      const created = await uploadVideo(file, {
        onProgress: (percent) => {
          if (percent === null) return;
          setUploadState((previous) =>
            previous.uploading ? { ...previous, progress: percent } : previous,
          );
        },
      });
      queryClient.setQueryData(['run', created.id], created);
      setSelectedRunId(created.id);
      setUploadState(IDLE_UPLOAD_STATE);
      void queryClient.invalidateQueries({ queryKey: ['runs'] });
    } catch (error) {
      setUploadState({
        uploading: false,
        progress: 0,
        fileName: file.name,
        errorMessage: describeActionError(error),
      });
    } finally {
      uploadLockRef.current = false;
    }
  };

  const handleCancel = (id: string) => {
    setActionError(null);
    cancelMutation.mutate(id);
  };

  const handleDelete = (id: string) => {
    setActionError(null);
    deleteMutation.mutate(id);
  };

  const disabledReason = healthLoading
    ? '正在检查服务状态…'
    : healthUnreachable
      ? 'Shell 不可达，暂时无法上传'
      : !healthReady
        ? 'Worker 尚未就绪，暂时无法上传'
        : null;

  const healthStatus = healthLoading
    ? { label: '检查服务状态…', dot: 'animate-pulse bg-slate-400', text: 'text-slate-300' }
    : healthUnreachable
      ? { label: 'Shell 不可达', dot: 'bg-rose-400', text: 'text-rose-200' }
      : healthReady
        ? { label: '服务正常', dot: 'bg-emerald-400', text: 'text-emerald-200' }
        : { label: 'Worker 未就绪', dot: 'bg-amber-400', text: 'text-amber-200' };

  return (
    <div className="flex min-h-screen flex-col bg-slate-950 text-slate-100 lg:h-screen">
      <header className="shrink-0 border-b border-slate-800/80 bg-slate-950/90 px-4 py-3 lg:px-6">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-3">
          <div className="flex items-baseline gap-3">
            <span className="text-xs font-semibold uppercase tracking-[0.25em] text-cyan-400">
              mocap_studio
            </span>
            <h1 className="text-lg font-semibold text-slate-50">视频动作捕捉</h1>
          </div>
          <span className="inline-flex items-center gap-2 rounded-full border border-slate-800 bg-slate-900/70 px-3 py-1 text-xs">
            <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${healthStatus.dot}`} />
            <span className={healthStatus.text}>{healthStatus.label}</span>
          </span>
        </div>
      </header>

      <HealthBanner health={health} isError={healthUnreachable} />

      {actionError ? (
        <div
          role="alert"
          className="shrink-0 border-b border-rose-500/30 bg-rose-500/10 px-4 py-2.5 text-sm text-rose-100 lg:px-6"
        >
          <div className="mx-auto flex max-w-[1600px] items-center justify-between gap-3">
            <p className="break-words">{actionError}</p>
            <button
              type="button"
              onClick={() => setActionError(null)}
              className="shrink-0 rounded-md border border-rose-400/40 px-2.5 py-1 text-xs transition hover:bg-rose-500/20"
            >
              关闭
            </button>
          </div>
        </div>
      ) : null}

      <main className="mx-auto grid min-h-0 w-full max-w-[1600px] flex-1 gap-4 overflow-y-auto p-4 lg:grid-cols-[minmax(340px,420px)_minmax(0,1fr)] lg:overflow-hidden lg:p-6">
        <div className="flex min-h-0 flex-col gap-4">
          <UploadPanel
            disabled={!healthReady}
            disabledReason={disabledReason}
            uploading={uploadState.uploading}
            progress={uploadState.progress}
            uploadingName={uploadState.fileName}
            errorMessage={uploadState.errorMessage}
            onSelectFile={handleSelectFile}
          />
          <RunList
            runs={runsQuery.data}
            isLoading={runsQuery.isLoading}
            isError={runsQuery.isError}
            errorMessage={runsQuery.isError ? describeActionError(runsQuery.error) : null}
            onRetry={() => void runsQuery.refetch()}
            selectedRunId={selectedRunId}
            onSelect={setSelectedRunId}
            cancellingId={cancellingId}
            deletingId={deletingId}
            onCancel={handleCancel}
            onDelete={handleDelete}
          />
        </div>

        <RunDetailView
          runId={selectedRunId}
          run={detailQuery.data}
          isLoading={detailQuery.isLoading}
          isError={detailQuery.isError}
          errorMessage={detailQuery.isError ? describeActionError(detailQuery.error) : null}
          onRetry={() => void detailQuery.refetch()}
          cancelling={selectedRunId !== null && cancellingId === selectedRunId}
          onCancel={handleCancel}
        />
      </main>
    </div>
  );
}
