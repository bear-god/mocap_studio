export type RunStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled';

export type StageName =
  | 'detection'
  | 'camera'
  | 'feature_extract'
  | 'generation'
  | 'glb_export';

export type StageStatus = 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';

export interface ErrorBody {
  code: string;
  message: string;
}

export interface ArtifactInfo {
  available: boolean;
  size_bytes: number | null;
  sha256: string | null;
}

export interface RunArtifacts {
  glb: ArtifactInfo;
  npz: ArtifactInfo;
}

export interface RunSummary {
  id: string;
  filename: string;
  video_stem: string;
  status: RunStatus;
  stage: StageName | null;
  progress: number;
  cancel_requested: boolean;
  error: ErrorBody | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  num_frames: number | null;
  fps: number;
  duration_ms: number | null;
  camera_backend: string | null;
  artifacts: RunArtifacts;
}

export interface RunParams {
  seed: number;
  cfg_scale: number;
  steps: number;
  max_frames: number;
  detector: string;
  camera: string;
  person_selection: string;
}

export interface Stage {
  name: StageName;
  status: StageStatus;
  progress: number;
  message: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface RunDetail extends RunSummary {
  params: RunParams;
  stages: Stage[];
}

export interface RunListResponse {
  runs: RunSummary[];
  total: number;
  limit: number;
  offset: number;
}

export type WorkerState = 'starting' | 'ready' | 'unavailable';

export interface WorkerHealth {
  state: WorkerState;
  protocol_version: number | null;
  worker_version: string | null;
  camera_backend: string | null;
  detector: string;
  device: string | null;
  restarts: number;
  last_error: ErrorBody | null;
}

export interface HealthResponse {
  status: 'ok' | 'degraded';
  version: string;
  uptime_s: number;
  worker: WorkerHealth;
  queue: {
    queued: number;
    running: string | null;
  };
}
