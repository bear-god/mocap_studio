import { useRef, useState } from 'react';
import type { ChangeEvent, DragEvent } from 'react';

interface UploadPanelProps {
  disabled: boolean;
  disabledReason: string | null;
  uploading: boolean;
  progress: number;
  uploadingName: string | null;
  errorMessage: string | null;
  onSelectFile: (file: File) => void;
}

export function UploadPanel({
  disabled,
  disabledReason,
  uploading,
  progress,
  uploadingName,
  errorMessage,
  onSelectFile,
}: UploadPanelProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragActive, setDragActive] = useState(false);
  const locked = disabled || uploading;

  const handleInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (file) onSelectFile(file);
  };

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    if (!locked) setDragActive(true);
  };

  const handleDragLeave = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
      setDragActive(false);
    }
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragActive(false);
    if (locked) return;
    const file = event.dataTransfer.files?.[0];
    if (file) onSelectFile(file);
  };

  return (
    <section
      aria-label="上传视频"
      className="shrink-0 rounded-xl border border-slate-800 bg-slate-900/70 p-4 shadow-lg shadow-slate-950/30"
    >
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-slate-100">上传视频</h2>
        <span className="text-[11px] text-slate-400">MP4 / MOV · 最大 500 MB</span>
      </div>

      <div
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        aria-disabled={locked}
        className={`mt-3 flex flex-col items-center justify-center rounded-lg border border-dashed px-3 py-5 text-center transition ${
          locked
            ? 'border-slate-800 bg-slate-950/40 text-slate-500'
            : dragActive
              ? 'border-cyan-400 bg-cyan-400/10 text-cyan-100'
              : 'border-slate-700 bg-slate-950/50 text-slate-300 hover:border-cyan-500/60'
        }`}
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 24 24"
          fill="none"
          className={`h-7 w-7 ${locked ? 'text-slate-600' : 'text-cyan-300'}`}
        >
          <path
            d="M12 16V5m0 0L8 9m4-4 4 4M5 15v2a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-2"
            stroke="currentColor"
            strokeWidth="1.7"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        <p className="mt-2 text-sm">
          {uploading
            ? `正在上传 ${uploadingName ?? ''}…`
            : dragActive
              ? '松开鼠标开始上传'
              : '将视频拖到此处'}
        </p>
        <p className="mt-1 text-xs text-slate-400">支持 .mp4 / .mov，单个文件不超过 500 MB</p>
        <button
          type="button"
          disabled={locked}
          onClick={() => inputRef.current?.click()}
          className="mt-3 inline-flex items-center justify-center rounded-lg bg-cyan-500 px-3.5 py-1.5 text-sm font-medium text-slate-950 transition hover:bg-cyan-400 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-300 disabled:cursor-not-allowed disabled:bg-slate-700 disabled:text-slate-400"
        >
          {uploading ? '上传中…' : '选择视频'}
        </button>
        <input
          ref={inputRef}
          type="file"
          accept=".mp4,.mov,video/mp4,video/quicktime"
          aria-label="选择视频文件"
          className="sr-only"
          disabled={locked}
          onChange={handleInputChange}
        />
        {disabledReason ? (
          <p className="mt-2 text-xs text-amber-200/80">{disabledReason}</p>
        ) : null}
      </div>

      {uploading ? (
        <div role="status" aria-live="polite" className="mt-3 space-y-1.5">
          <div className="flex items-center justify-between gap-2 text-xs text-slate-300">
            <span className="truncate">正在上传 {uploadingName}</span>
            <span className="tabular-nums text-cyan-200">{progress}%</span>
          </div>
          <progress
            className="mocap-progress"
            max={100}
            value={progress}
            aria-label="上传进度"
          />
        </div>
      ) : null}

      {errorMessage ? (
        <div
          role="alert"
          className="mt-3 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-sm text-rose-100"
        >
          {errorMessage}
        </div>
      ) : null}
    </section>
  );
}
