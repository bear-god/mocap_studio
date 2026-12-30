use crate::config::Config;
use crate::db::Db;
use crate::error::ErrorBody;
use crate::model::{HealthQueue, HealthResponse, HealthWorker, RunDetail};
use axum::http::StatusCode;
use serde::{Deserialize, Serialize};
use std::sync::Arc;
use std::time::Instant;
use tokio::sync::{mpsc, oneshot, RwLock};

pub const SERVER_VERSION: &str = env!("CARGO_PKG_VERSION");
pub const DEFAULT_DETECTOR: &str = "yolo26m";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum WorkerState {
    Starting,
    Ready,
    Unavailable,
}

impl WorkerState {
    pub fn as_str(self) -> &'static str {
        match self {
            WorkerState::Starting => "starting",
            WorkerState::Ready => "ready",
            WorkerState::Unavailable => "unavailable",
        }
    }
}

#[derive(Debug, Clone)]
pub struct WorkerStatus {
    pub state: WorkerState,
    pub protocol_version: Option<u32>,
    pub worker_version: Option<String>,
    pub camera_backend: Option<String>,
    pub detector: Option<String>,
    pub device: Option<String>,
    pub restarts: u64,
    pub last_error: Option<ErrorBody>,
}

impl WorkerStatus {
    pub fn initial(config_missing: bool) -> Self {
        if config_missing {
            Self {
                state: WorkerState::Unavailable,
                protocol_version: None,
                worker_version: None,
                camera_backend: None,
                detector: Some(DEFAULT_DETECTOR.to_string()),
                device: None,
                restarts: 0,
                last_error: Some(ErrorBody::new(
                    "worker_config_missing",
                    "MOCAP_WORKER_PYTHON and MOCAP_ENGINE_ROOT are required",
                )),
            }
        } else {
            Self {
                state: WorkerState::Starting,
                protocol_version: None,
                worker_version: None,
                camera_backend: None,
                detector: Some(DEFAULT_DETECTOR.to_string()),
                device: None,
                restarts: 0,
                last_error: None,
            }
        }
    }

    pub fn health(&self) -> HealthWorker {
        HealthWorker {
            state: self.state.as_str().to_string(),
            protocol_version: self.protocol_version,
            worker_version: self.worker_version.clone(),
            camera_backend: self.camera_backend.clone(),
            detector: self
                .detector
                .clone()
                .or_else(|| Some(DEFAULT_DETECTOR.to_string())),
            device: self.device.clone(),
            restarts: self.restarts,
            last_error: self.last_error.clone(),
        }
    }
}

pub enum ControlMsg {
    RunQueued,
    Cancel {
        run_id: String,
        reply: oneshot::Sender<Result<(StatusCode, RunDetail), crate::error::ApiError>>,
    },
    Shutdown {
        reply: oneshot::Sender<()>,
    },
}

pub struct Runtime {
    pub worker: RwLock<WorkerStatus>,
    pub active_run: RwLock<Option<String>>,
    pub tx: mpsc::UnboundedSender<ControlMsg>,
}

impl Runtime {
    pub fn new(initial: WorkerStatus, tx: mpsc::UnboundedSender<ControlMsg>) -> Arc<Self> {
        Arc::new(Self {
            worker: RwLock::new(initial),
            active_run: RwLock::new(None),
            tx,
        })
    }

    pub async fn worker_status(&self) -> WorkerStatus {
        self.worker.read().await.clone()
    }

    pub async fn set_worker_status(&self, status: WorkerStatus) {
        *self.worker.write().await = status;
    }

    pub async fn active_run(&self) -> Option<String> {
        self.active_run.read().await.clone()
    }

    pub async fn set_active_run(&self, run_id: Option<String>) {
        *self.active_run.write().await = run_id;
    }
}

pub struct AppState {
    pub config: Arc<Config>,
    pub db: Db,
    pub runtime: Arc<Runtime>,
    pub started_at: Instant,
}

impl AppState {
    pub async fn health(&self) -> HealthResponse {
        let worker = self.runtime.worker_status().await;
        let queued = self.db.count_queued().await.unwrap_or_else(|err| {
            tracing::error!(error = %err, "failed to count queued runs");
            0
        });
        let running = self.runtime.active_run().await;
        HealthResponse {
            status: if worker.state == WorkerState::Ready {
                "ok".to_string()
            } else {
                "degraded".to_string()
            },
            version: SERVER_VERSION.to_string(),
            uptime_s: self.started_at.elapsed().as_secs(),
            worker: worker.health(),
            queue: HealthQueue { queued, running },
        }
    }
}
