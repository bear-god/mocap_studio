use crate::api::build_router;
use crate::config::Config;
use crate::db::Db;
use crate::logging::{init_logging, register_log_file, LogGuard};
use crate::meta::write_meta;
use crate::model::now_timestamp;
use crate::orchestrator;
use crate::state::{AppState, ControlMsg, Runtime, WorkerStatus};
use std::fmt;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::{mpsc, oneshot};
use tokio::task::JoinHandle;

#[derive(Debug)]
pub enum ServerError {
    Io(std::io::Error),
    Db(crate::db::DbError),
    Bind(std::io::Error),
}

impl fmt::Display for ServerError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ServerError::Io(err) => write!(f, "io error: {err}"),
            ServerError::Db(err) => write!(f, "database error: {err}"),
            ServerError::Bind(err) => write!(f, "failed to bind listener: {err}"),
        }
    }
}

impl std::error::Error for ServerError {}

impl From<std::io::Error> for ServerError {
    fn from(value: std::io::Error) -> Self {
        ServerError::Io(value)
    }
}

impl From<crate::db::DbError> for ServerError {
    fn from(value: crate::db::DbError) -> Self {
        ServerError::Db(value)
    }
}

impl From<sqlx::Error> for ServerError {
    fn from(value: sqlx::Error) -> Self {
        ServerError::Db(crate::db::DbError::Sqlx(value))
    }
}

pub struct ServerHandle {
    pub addr: SocketAddr,
    pub state: Arc<AppState>,
    axum_shutdown: Option<oneshot::Sender<()>>,
    server_task: Option<JoinHandle<()>>,
    orchestrator_task: Option<JoinHandle<()>>,
    log_guard: Option<LogGuard>,
}

impl ServerHandle {
    pub fn base_url(&self) -> String {
        format!("http://{}", self.addr)
    }

    pub async fn shutdown(mut self) {
        self.shutdown_inner().await;
    }

    async fn shutdown_inner(&mut self) {
        let (reply_tx, reply_rx) = oneshot::channel();
        if self
            .state
            .runtime
            .tx
            .send(ControlMsg::Shutdown { reply: reply_tx })
            .is_ok()
        {
            let wait = self.state.config.timeouts.shutdown_grace
                + self.state.config.timeouts.shutdown_term
                + Duration::from_secs(5);
            if tokio::time::timeout(wait, reply_rx).await.is_err() {
                tracing::warn!("orchestrator shutdown timed out");
            }
        }
        if let Some(tx) = self.axum_shutdown.take() {
            let _ = tx.send(());
        }
        if let Some(mut task) = self.server_task.take() {
            if tokio::time::timeout(Duration::from_secs(5), &mut task)
                .await
                .is_err()
            {
                tracing::warn!("http server shutdown timed out");
                task.abort();
            }
        }
        if let Some(mut task) = self.orchestrator_task.take() {
            if tokio::time::timeout(Duration::from_secs(5), &mut task)
                .await
                .is_err()
            {
                tracing::warn!("orchestrator task shutdown timed out");
                task.abort();
            }
        }
        self.log_guard.take();
    }
}

impl Drop for ServerHandle {
    fn drop(&mut self) {
        if let Some(tx) = self.axum_shutdown.take() {
            let _ = tx.send(());
        }
        if let Some(task) = self.server_task.take() {
            task.abort();
        }
        if let Some(task) = self.orchestrator_task.take() {
            task.abort();
        }
    }
}

pub async fn start_server(mut config: Config) -> Result<ServerHandle, ServerError> {
    std::fs::create_dir_all(&config.output_dir)?;
    config.output_dir = std::fs::canonicalize(&config.output_dir)?;
    let runs_dir = config.runs_dir();
    std::fs::create_dir_all(&runs_dir)?;

    init_logging();
    let log_guard = register_log_file(&config.output_dir)?;

    let db = Db::connect_and_migrate(&config.db_path).await?;
    let recovery_now = now_timestamp();
    let recovered = db.recover_interrupted_runs(&recovery_now).await?;
    for row in recovered {
        let run_dir = config.run_dir(&row.id);
        if let Err(err) = std::fs::create_dir_all(&run_dir) {
            tracing::warn!(error = %err, run_id = %row.id, "failed to create recovered run directory");
            continue;
        }
        if let Err(err) = write_meta(&run_dir, &row).await {
            tracing::warn!(error = %err, run_id = %row.id, "failed to rewrite meta for recovered run");
        }
    }

    let listener = tokio::net::TcpListener::bind(config.bind)
        .await
        .map_err(ServerError::Bind)?;
    let addr = listener.local_addr().map_err(ServerError::Bind)?;

    let initial_status = WorkerStatus::initial(config.worker_config_missing());
    let (tx, rx) = mpsc::unbounded_channel();
    let runtime = Runtime::new(initial_status, tx);
    let config = Arc::new(config);
    let state = Arc::new(AppState {
        config: config.clone(),
        db,
        runtime,
        started_at: Instant::now(),
    });
    let orchestrator_task = orchestrator::spawn(state.clone(), rx);

    let app = build_router(state.clone());
    let (axum_shutdown_tx, axum_shutdown_rx) = oneshot::channel::<()>();
    let server_task = tokio::spawn(async move {
        let result = axum::serve(listener, app)
            .with_graceful_shutdown(async move {
                let _ = axum_shutdown_rx.await;
            })
            .await;
        if let Err(err) = result {
            tracing::error!(error = %err, "http server stopped with error");
        }
    });
    tracing::info!(addr = %addr, "mocap shell listening");
    Ok(ServerHandle {
        addr,
        state,
        axum_shutdown: Some(axum_shutdown_tx),
        server_task: Some(server_task),
        orchestrator_task: Some(orchestrator_task),
        log_guard: Some(log_guard),
    })
}
