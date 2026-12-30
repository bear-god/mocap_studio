use crate::db::{CancelFinish, FailureFinish, StageUpdate, SuccessFinish};
use crate::error::{sanitize_message, ApiError, ErrorBody};
use crate::meta::write_meta;
use crate::model::{hex_string, now_timestamp, RunDetail, RunStatus, StageName, StageStatus};
use crate::protocol::{
    parse_worker_event, ArtifactClaim, ArtifactsPayload, Command, DoneStatus, StageEventStatus,
    WorkerEvent, WorkerEventParseError, PROTOCOL_VERSION,
};
use crate::state::{AppState, ControlMsg, WorkerState, WorkerStatus, DEFAULT_DETECTOR};
use crate::worker::{self, ExitInfo, WorkerHandle, WorkerMsg};
use axum::http::StatusCode;
use sha2::{Digest, Sha256};
use std::io;
use std::sync::Arc;
use std::time::Duration;
use tokio::io::AsyncReadExt;
use tokio::sync::{mpsc, oneshot};
use tokio::task::JoinHandle;
use tokio::time::Instant;

pub fn spawn(state: Arc<AppState>, rx: mpsc::UnboundedReceiver<ControlMsg>) -> JoinHandle<()> {
    tokio::spawn(async move {
        run(state, rx).await;
    })
}

enum Selected {
    Control(Option<ControlMsg>),
    Worker(Option<WorkerMsg>),
    Deadline,
}

struct PingPending {
    cmd_id: String,
    deadline: Instant,
}

struct ActiveRun {
    run_id: String,
    cmd_id: String,
    dispatched_at: Instant,
    first_stage_seen: bool,
    cancel_sent_at: Option<Instant>,
    cancel_cmd_id: Option<String>,
    last_stage_idx: Option<usize>,
    completed_upto: usize,
}

enum ShutdownPhase {
    Grace,
    Term,
    Kill,
}

struct ShutdownState {
    reply: Option<oneshot::Sender<()>>,
    phase: ShutdownPhase,
    deadline: Instant,
}

struct Orchestrator {
    state: Arc<AppState>,
    worker_handle: Option<WorkerHandle>,
    worker_status: WorkerStatus,
    active: Option<ActiveRun>,
    cmd_counter: u64,
    generation: u64,
    ready_deadline: Option<Instant>,
    load_cmd_id: Option<String>,
    ping_next_at: Option<Instant>,
    ping_pending: Option<PingPending>,
    consecutive_failures: u32,
    restarts: u64,
    last_error: Option<ErrorBody>,
    next_spawn_at: Option<Instant>,
    load_retry_at: Option<Instant>,
    shutting_down: Option<ShutdownState>,
}

impl Orchestrator {
    async fn new(state: Arc<AppState>) -> Self {
        let worker_status = state.runtime.worker_status().await;
        Self {
            state,
            worker_handle: None,
            worker_status,
            active: None,
            cmd_counter: 0,
            generation: 0,
            ready_deadline: None,
            load_cmd_id: None,
            ping_next_at: None,
            ping_pending: None,
            consecutive_failures: 0,
            restarts: 0,
            last_error: None,
            next_spawn_at: None,
            load_retry_at: None,
            shutting_down: None,
        }
    }

    fn timeouts(&self) -> &crate::config::Timeouts {
        &self.state.config.timeouts
    }

    fn config_missing(&self) -> bool {
        self.state.config.worker_config_missing()
    }

    fn next_cmd_id(&mut self) -> String {
        self.cmd_counter += 1;
        format!("cmd-{:03}", self.cmd_counter)
    }

    async fn publish_worker(&self) {
        self.state
            .runtime
            .set_worker_status(self.worker_status.clone())
            .await;
    }

    fn next_deadline(&self) -> Option<Instant> {
        let mut best: Option<Instant> = None;
        let mut consider = |deadline: Option<Instant>| {
            if let Some(deadline) = deadline {
                best = Some(match best {
                    Some(current) => current.min(deadline),
                    None => deadline,
                });
            }
        };
        if let Some(shutdown) = self.shutting_down.as_ref() {
            consider(Some(shutdown.deadline));
            return best;
        }
        consider(self.next_spawn_at);
        consider(self.load_retry_at);
        consider(self.ready_deadline);
        if let Some(pending) = self.ping_pending.as_ref() {
            consider(Some(pending.deadline));
        } else if self.worker_status.state == WorkerState::Ready
            && self.active.is_none()
            && self.worker_handle.is_some()
        {
            consider(self.ping_next_at);
        }
        if let Some(active) = self.active.as_ref() {
            if !active.first_stage_seen {
                consider(Some(
                    active.dispatched_at + self.state.config.timeouts.dispatch,
                ));
            }
            if let Some(sent) = active.cancel_sent_at {
                consider(Some(sent + self.state.config.timeouts.cancel));
            }
        }
        best
    }

    async fn spawn_worker(&mut self, worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>) {
        if self.config_missing() || self.shutting_down.is_some() {
            return;
        }
        self.generation += 1;
        match worker::spawn(&self.state.config, self.generation) {
            Ok((mut handle, rx)) => {
                let cmd_id = self.next_cmd_id();
                self.load_cmd_id = Some(cmd_id.clone());
                self.ready_deadline = Some(Instant::now() + self.timeouts().ready);
                self.ping_next_at = None;
                self.ping_pending = None;
                self.load_retry_at = None;
                self.worker_status.state = WorkerState::Starting;
                self.worker_status.protocol_version = None;
                self.worker_status.worker_version = None;
                self.worker_status.camera_backend = None;
                self.worker_status.device = None;
                self.worker_status.detector = Some(DEFAULT_DETECTOR.to_string());
                self.worker_status.restarts = self.restarts;
                self.worker_status.last_error = self.last_error.clone();
                self.publish_worker().await;
                *worker_rx = Some(rx);
                tracing::info!(
                    pid = handle.pid,
                    generation = self.generation,
                    "spawned worker process"
                );
                if let Err(err) = handle
                    .send_command(&Command::Load {
                        protocol_version: PROTOCOL_VERSION,
                        cmd_id,
                    })
                    .await
                {
                    tracing::error!(error = %err, "failed to send load command to worker");
                    let message = format!("Failed to send load command: {err}");
                    self.last_error = Some(ErrorBody::new("worker_crashed", message));
                    self.ready_deadline = None;
                    self.load_cmd_id = None;
                    self.worker_status.state = WorkerState::Unavailable;
                    self.worker_status.last_error = self.last_error.clone();
                    self.publish_worker().await;
                    handle.kill(libc::SIGKILL);
                }
                self.worker_handle = Some(handle);
            }
            Err(err) => {
                tracing::error!(error = %err, "failed to spawn worker process");
                let error =
                    ErrorBody::new("worker_crashed", format!("Failed to spawn worker: {err}"));
                self.schedule_backoff(error, worker_rx).await;
            }
        }
    }

    async fn schedule_backoff(
        &mut self,
        error: ErrorBody,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) {
        let delay = self.next_failure_delay();
        self.restarts += 1;
        self.last_error = Some(error.clone());
        self.ready_deadline = None;
        self.load_cmd_id = None;
        self.ping_next_at = None;
        self.ping_pending = None;
        self.load_retry_at = None;
        self.worker_handle = None;
        *worker_rx = None;
        self.worker_status = WorkerStatus {
            state: WorkerState::Unavailable,
            protocol_version: None,
            worker_version: None,
            camera_backend: None,
            detector: Some(DEFAULT_DETECTOR.to_string()),
            device: None,
            restarts: self.restarts,
            last_error: Some(error),
        };
        self.next_spawn_at = Some(Instant::now() + delay);
        self.publish_worker().await;
        tracing::warn!(
            delay_ms = delay.as_millis() as u64,
            consecutive_failures = self.consecutive_failures,
            restarts = self.restarts,
            "worker restart scheduled"
        );
    }

    fn next_failure_delay(&mut self) -> Duration {
        self.consecutive_failures += 1;
        let index = self.consecutive_failures as usize;
        let timeouts = &self.state.config.timeouts;
        if index <= timeouts.backoff.len() {
            timeouts.backoff[index - 1]
        } else {
            timeouts.unavailable_retry
        }
    }

    async fn schedule_load_retry(&mut self, error: ErrorBody) {
        let delay = self.next_failure_delay();
        let code = error.code.clone();
        self.last_error = Some(error.clone());
        self.ready_deadline = None;
        self.load_cmd_id = None;
        self.ping_next_at = None;
        self.ping_pending = None;
        self.load_retry_at = Some(Instant::now() + delay);
        self.worker_status.state = WorkerState::Unavailable;
        self.worker_status.protocol_version = None;
        self.worker_status.worker_version = None;
        self.worker_status.camera_backend = None;
        self.worker_status.device = None;
        self.worker_status.detector = Some(DEFAULT_DETECTOR.to_string());
        self.worker_status.restarts = self.restarts;
        self.worker_status.last_error = Some(error);
        self.publish_worker().await;
        tracing::warn!(
            code = %code,
            delay_ms = delay.as_millis() as u64,
            consecutive_failures = self.consecutive_failures,
            "worker load failed; retrying load on same worker"
        );
    }

    async fn terminate_worker_for_restart(
        &mut self,
        last_error: ErrorBody,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) {
        self.last_error = Some(last_error.clone());
        self.ready_deadline = None;
        self.load_cmd_id = None;
        self.ping_next_at = None;
        self.ping_pending = None;
        self.load_retry_at = None;
        self.worker_status.state = WorkerState::Unavailable;
        self.worker_status.protocol_version = None;
        self.worker_status.worker_version = None;
        self.worker_status.camera_backend = None;
        self.worker_status.device = None;
        self.worker_status.detector = Some(DEFAULT_DETECTOR.to_string());
        self.worker_status.restarts = self.restarts;
        self.worker_status.last_error = Some(last_error.clone());
        self.publish_worker().await;
        if let Some(handle) = self.worker_handle.as_ref() {
            tracing::warn!(pid = handle.pid, "terminating worker process");
            handle.kill(libc::SIGKILL);
        } else {
            self.schedule_backoff(last_error, worker_rx).await;
        }
    }

    async fn fail_active_run(
        &mut self,
        error_code: &str,
        error_message: &str,
        duration_ms: Option<i64>,
        num_frames: Option<i64>,
    ) -> bool {
        let Some(active) = self.active.take() else {
            return false;
        };
        let finished_at = now_timestamp();
        let result = self
            .state
            .db
            .finalize_failed(FailureFinish {
                run_id: active.run_id.clone(),
                finished_at,
                error_code: error_code.to_string(),
                error_message: error_message.to_string(),
                duration_ms,
                num_frames,
            })
            .await;
        match result {
            Ok(Some(_)) => {
                refresh_meta(&self.state, &active.run_id).await;
                tracing::warn!(
                    run_id = %active.run_id,
                    error_code,
                    "run failed"
                );
            }
            Ok(None) => {
                tracing::warn!(
                    run_id = %active.run_id,
                    "ignoring failure for already-terminal run"
                );
            }
            Err(err) => {
                tracing::error!(error = %err, run_id = %active.run_id, "failed to persist run failure");
            }
        }
        self.state.runtime.set_active_run(None).await;
        true
    }

    async fn fail_active_cancelled_timeout(&mut self, run_id: &str) {
        let finished_at = now_timestamp();
        let result = self
            .state
            .db
            .finalize_cancelled(CancelFinish {
                run_id: run_id.to_string(),
                finished_at,
                duration_ms: None,
            })
            .await;
        match result {
            Ok(Some(_)) => refresh_meta(&self.state, run_id).await,
            Ok(None) => {}
            Err(err) => {
                tracing::error!(error = %err, run_id, "failed to persist cancel timeout");
            }
        }
        self.active = None;
        self.state.runtime.set_active_run(None).await;
    }

    async fn protocol_violation(
        &mut self,
        message: &str,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) {
        let message = sanitize_message(message);
        tracing::error!(message = %message, "worker protocol violation");
        self.fail_active_run("worker_protocol_error", &message, None, None)
            .await;
        let error = ErrorBody::new("worker_protocol_error", message);
        self.terminate_worker_for_restart(error, worker_rx).await;
    }

    async fn try_dispatch_next(
        &mut self,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) {
        if self.shutting_down.is_some() {
            return;
        }
        if self.worker_status.state != WorkerState::Ready || self.active.is_some() {
            return;
        }
        if self.worker_handle.is_none() {
            return;
        }
        loop {
            let row = match self.state.db.oldest_queued().await {
                Ok(Some(row)) => row,
                Ok(None) => return,
                Err(err) => {
                    tracing::error!(error = %err, "failed to load next queued run");
                    return;
                }
            };
            let started_at = now_timestamp();
            let camera = self.worker_status.camera_backend.clone();
            let worker_version = self.worker_status.worker_version.clone();
            let marked = match self
                .state
                .db
                .mark_running(
                    &row.id,
                    &started_at,
                    camera.as_deref(),
                    worker_version.as_deref(),
                )
                .await
            {
                Ok(marked) => marked,
                Err(err) => {
                    tracing::error!(error = %err, run_id = %row.id, "failed to mark run running");
                    return;
                }
            };
            if !marked {
                continue;
            }
            refresh_meta(&self.state, &row.id).await;
            let cmd_id = self.next_cmd_id();
            let run_dir = self.state.config.run_dir(&row.id);
            let video_path = run_dir.join(format!("input.{}", row.input_ext));
            let command = Command::Run {
                protocol_version: PROTOCOL_VERSION,
                cmd_id: cmd_id.clone(),
                run_id: row.id.clone(),
                video_path: video_path.to_string_lossy().to_string(),
                output_dir: run_dir.to_string_lossy().to_string(),
                params: row.params(),
            };
            let send_result = match self.worker_handle.as_mut() {
                Some(handle) => handle.send_command(&command).await,
                None => Err(io::Error::new(
                    io::ErrorKind::NotConnected,
                    "worker process is not running",
                )),
            };
            if let Err(err) = send_result {
                let message = format!("Failed to send run command to worker: {err}");
                tracing::error!(error = %err, run_id = %row.id, "failed to dispatch run");
                let finished_at = now_timestamp();
                let _ = self
                    .state
                    .db
                    .finalize_failed(FailureFinish {
                        run_id: row.id.clone(),
                        finished_at,
                        error_code: "worker_crashed".to_string(),
                        error_message: message.clone(),
                        duration_ms: None,
                        num_frames: None,
                    })
                    .await;
                refresh_meta(&self.state, &row.id).await;
                let error = ErrorBody::new("worker_crashed", message);
                self.terminate_worker_for_restart(error, worker_rx).await;
                return;
            }
            self.active = Some(ActiveRun {
                run_id: row.id.clone(),
                cmd_id,
                dispatched_at: Instant::now(),
                first_stage_seen: false,
                cancel_sent_at: None,
                cancel_cmd_id: None,
                last_stage_idx: None,
                completed_upto: 0,
            });
            self.state
                .runtime
                .set_active_run(Some(row.id.clone()))
                .await;
            self.ping_next_at = None;
            self.ping_pending = None;
            tracing::info!(run_id = %row.id, "dispatched run to worker");
            return;
        }
    }

    async fn handle_control(
        &mut self,
        message: ControlMsg,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) -> bool {
        match message {
            ControlMsg::RunQueued => {
                if self.shutting_down.is_none() {
                    self.try_dispatch_next(worker_rx).await;
                }
                true
            }
            ControlMsg::Cancel { run_id, reply } => {
                let result = self.handle_cancel(&run_id).await;
                let _ = reply.send(result);
                true
            }
            ControlMsg::Shutdown { reply } => self.begin_shutdown(Some(reply), worker_rx).await,
        }
    }

    async fn begin_shutdown(
        &mut self,
        reply: Option<oneshot::Sender<()>>,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) -> bool {
        if self.shutting_down.is_some() {
            return true;
        }
        self.next_spawn_at = None;
        self.load_retry_at = None;
        self.ready_deadline = None;
        self.load_cmd_id = None;
        self.ping_next_at = None;
        self.ping_pending = None;
        self.worker_status.state = WorkerState::Unavailable;
        self.publish_worker().await;
        let now = Instant::now();
        if self.worker_handle.is_some() {
            let cmd_id = self.next_cmd_id();
            let handle = self.worker_handle.as_mut().unwrap();
            let send_result = handle
                .send_command(&Command::Shutdown {
                    protocol_version: PROTOCOL_VERSION,
                    cmd_id,
                })
                .await;
            let (phase, deadline) = match send_result {
                Ok(()) => {
                    tracing::info!("sent shutdown command to worker");
                    (
                        ShutdownPhase::Grace,
                        now + self.state.config.timeouts.shutdown_grace,
                    )
                }
                Err(err) => {
                    tracing::warn!(error = %err, "failed to send shutdown command, sending SIGTERM");
                    handle.kill(libc::SIGTERM);
                    (
                        ShutdownPhase::Term,
                        now + self.state.config.timeouts.shutdown_term,
                    )
                }
            };
            self.shutting_down = Some(ShutdownState {
                reply,
                phase,
                deadline,
            });
            true
        } else {
            if let Some(reply) = reply {
                let _ = reply.send(());
            }
            *worker_rx = None;
            false
        }
    }

    fn finish_shutdown(&mut self) -> bool {
        if let Some(shutdown) = self.shutting_down.take() {
            if let Some(reply) = shutdown.reply {
                let _ = reply.send(());
            }
        }
        false
    }

    async fn handle_cancel(&mut self, run_id: &str) -> Result<(StatusCode, RunDetail), ApiError> {
        if uuid::Uuid::parse_str(run_id).is_err() {
            return Err(ApiError::not_found());
        }
        let row = self
            .state
            .db
            .get_run_row(run_id)
            .await
            .map_err(|err| {
                tracing::error!(error = %err, run_id, "failed to load run for cancel");
                ApiError::internal("Failed to load run")
            })?
            .ok_or_else(ApiError::not_found)?;
        match row.status {
            RunStatus::Queued => {
                let now = now_timestamp();
                let changed = self
                    .state
                    .db
                    .cancel_queued(run_id, &now)
                    .await
                    .map_err(|err| {
                        tracing::error!(error = %err, run_id, "failed to cancel queued run");
                        ApiError::internal("Failed to cancel run")
                    })?;
                if changed {
                    refresh_meta(&self.state, run_id).await;
                }
                let detail = load_detail(&self.state, run_id).await?;
                Ok((StatusCode::ACCEPTED, detail))
            }
            RunStatus::Running => {
                self.state
                    .db
                    .set_cancel_requested(run_id)
                    .await
                    .map_err(|err| {
                        tracing::error!(error = %err, run_id, "failed to mark cancel requested");
                        ApiError::internal("Failed to cancel run")
                    })?;
                let should_send = self.active.as_ref().is_some_and(|active| {
                    active.run_id == run_id && active.cancel_sent_at.is_none()
                });
                if should_send {
                    let cmd_id = self.next_cmd_id();
                    let send_result = match self.worker_handle.as_mut() {
                        Some(handle) => {
                            handle
                                .send_command(&Command::Cancel {
                                    protocol_version: PROTOCOL_VERSION,
                                    cmd_id: cmd_id.clone(),
                                    run_id: run_id.to_string(),
                                })
                                .await
                        }
                        None => Err(io::Error::new(
                            io::ErrorKind::NotConnected,
                            "worker process is not running",
                        )),
                    };
                    if let Err(err) = send_result {
                        tracing::warn!(error = %err, run_id, "failed to send cancel command");
                    }
                    if let Some(active) = self.active.as_mut() {
                        if active.run_id == run_id {
                            active.cancel_sent_at = Some(Instant::now());
                            active.cancel_cmd_id = Some(cmd_id);
                        }
                    }
                    tracing::info!(run_id, "cancel requested for running run");
                }
                let detail = load_detail(&self.state, run_id).await?;
                Ok((StatusCode::ACCEPTED, detail))
            }
            RunStatus::Cancelled => {
                let detail = load_detail(&self.state, run_id).await?;
                Ok((StatusCode::OK, detail))
            }
            RunStatus::Succeeded | RunStatus::Failed => Err(ApiError::run_not_active()),
        }
    }

    async fn handle_worker_msg(
        &mut self,
        message: WorkerMsg,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) -> bool {
        match message {
            WorkerMsg::Line(line) => {
                self.handle_worker_line(&line, worker_rx).await;
                true
            }
            WorkerMsg::Overlong => {
                let message = "Worker stdout line exceeds the 1 MiB protocol limit";
                tracing::error!(message, "worker protocol violation");
                self.fail_active_run("worker_protocol_error", message, None, None)
                    .await;
                let error = ErrorBody::new("worker_protocol_error", message);
                self.terminate_worker_for_restart(error, worker_rx).await;
                true
            }
            WorkerMsg::StdoutError(message) => {
                tracing::warn!(error = %message, "worker stdout read error");
                true
            }
            WorkerMsg::Exit(info) => self.handle_worker_exit(info, worker_rx).await,
        }
    }

    async fn handle_worker_line(
        &mut self,
        line: &str,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) {
        match parse_worker_event(line) {
            Ok(event) => self.handle_event(event, worker_rx).await,
            Err(WorkerEventParseError::InvalidJson(err)) => {
                let snippet: String = line.chars().take(200).collect();
                tracing::warn!(
                    line = %snippet,
                    error = %err,
                    "discarding non-JSON worker stdout line"
                );
            }
            Err(WorkerEventParseError::InvalidMessage(reason)) => {
                let snippet: String = line.chars().take(200).collect();
                tracing::warn!(
                    line = %snippet,
                    reason = %reason,
                    "discarding invalid worker message"
                );
            }
            Err(WorkerEventParseError::UnsupportedProtocolVersion(version)) => {
                let message = format!("Worker sent unsupported protocol_version {version}");
                tracing::error!(message = %message, "worker protocol violation");
                self.fail_active_run("worker_protocol_error", &message, None, None)
                    .await;
                let error = ErrorBody::new("unsupported_protocol_version", message);
                self.terminate_worker_for_restart(error, worker_rx).await;
            }
        }
    }

    async fn handle_event(
        &mut self,
        event: WorkerEvent,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) {
        match event {
            WorkerEvent::Ready {
                cmd_id,
                worker_version,
                engine,
                ..
            } => {
                if self.shutting_down.is_some() {
                    tracing::info!("ignoring ready event during shutdown");
                    return;
                }
                if self.load_cmd_id.as_deref() != Some(cmd_id.as_str()) {
                    self.protocol_violation(
                        "Worker sent ready without a matching load command",
                        worker_rx,
                    )
                    .await;
                    return;
                }
                if !matches!(
                    engine.camera_backend.as_str(),
                    "pi4" | "vggt" | "simplevo" | "static"
                ) || engine.detector.is_empty()
                    || !matches!(engine.device.as_str(), "cuda" | "cpu")
                {
                    self.protocol_violation("Worker sent invalid engine info in ready", worker_rx)
                        .await;
                    return;
                }
                self.load_cmd_id = None;
                self.ready_deadline = None;
                self.load_retry_at = None;
                self.ping_pending = None;
                self.consecutive_failures = 0;
                self.last_error = None;
                self.ping_next_at = Some(Instant::now() + self.timeouts().ping_interval);
                self.worker_status = WorkerStatus {
                    state: WorkerState::Ready,
                    protocol_version: Some(PROTOCOL_VERSION),
                    worker_version: Some(worker_version.clone()),
                    camera_backend: Some(engine.camera_backend.clone()),
                    detector: Some(engine.detector.clone()),
                    device: Some(engine.device.clone()),
                    restarts: self.restarts,
                    last_error: None,
                };
                self.publish_worker().await;
                tracing::info!(
                    worker_version = %worker_version,
                    camera_backend = %engine.camera_backend,
                    device = %engine.device,
                    "worker ready"
                );
                self.try_dispatch_next(worker_rx).await;
            }
            WorkerEvent::Stage {
                run_id,
                stage,
                status,
                progress,
                message,
                ..
            } => {
                self.handle_stage(run_id, stage, status, progress, message, worker_rx)
                    .await;
            }
            WorkerEvent::Done {
                cmd_id,
                run_id,
                status,
                error,
                num_frames,
                fps,
                duration_ms,
                artifacts,
                ..
            } => {
                self.handle_done(
                    cmd_id,
                    run_id,
                    status,
                    error,
                    num_frames,
                    fps,
                    duration_ms,
                    artifacts,
                    worker_rx,
                )
                .await;
            }
            WorkerEvent::Error {
                cmd_id,
                run_id,
                code,
                message,
                fatal,
                ..
            } => {
                self.handle_worker_error(cmd_id, run_id, code, message, fatal, worker_rx)
                    .await;
            }
            WorkerEvent::Pong { cmd_id, .. } => {
                if let Some(pending) = self.ping_pending.as_ref() {
                    if pending.cmd_id == cmd_id {
                        self.ping_pending = None;
                    } else {
                        tracing::debug!(cmd_id = %cmd_id, "ignoring pong with unknown cmd_id");
                    }
                } else {
                    tracing::debug!(cmd_id = %cmd_id, "ignoring unsolicited pong");
                }
            }
        }
    }

    async fn handle_stage(
        &mut self,
        run_id: String,
        stage: StageName,
        status: StageEventStatus,
        progress: i64,
        message: String,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) {
        let Some(active) = self.active.as_ref() else {
            tracing::warn!(run_id = %run_id, "discarding stage event for inactive run");
            return;
        };
        if active.run_id != run_id {
            tracing::warn!(
                run_id = %run_id,
                active_run_id = %active.run_id,
                "discarding stage event for non-active run"
            );
            return;
        }
        if !(0..=100).contains(&progress) {
            self.protocol_violation(
                &format!("Stage progress out of range: {progress}"),
                worker_rx,
            )
            .await;
            return;
        }
        match status {
            StageEventStatus::Running => {
                if progress >= 100 {
                    self.protocol_violation(
                        "Stage running event must have progress < 100",
                        worker_rx,
                    )
                    .await;
                    return;
                }
            }
            StageEventStatus::Completed => {
                if progress != 100 {
                    self.protocol_violation(
                        "Stage completed event must have progress 100",
                        worker_rx,
                    )
                    .await;
                    return;
                }
            }
        }
        let idx = stage.index();
        let (last_idx, completed_upto) = {
            let active = self.active.as_ref().unwrap();
            (active.last_stage_idx, active.completed_upto)
        };
        let late_event = last_idx.is_some_and(|last| idx < last);
        let duplicate_completed = last_idx.is_some_and(|last| idx == last && last < completed_upto);
        match last_idx {
            None => {
                if idx != 0 {
                    self.protocol_violation("First stage event must be detection", worker_rx)
                        .await;
                    return;
                }
                if status != StageEventStatus::Running || progress != 0 {
                    self.protocol_violation(
                        "First event for detection must be running at progress 0",
                        worker_rx,
                    )
                    .await;
                    return;
                }
            }
            Some(last) => {
                if idx == last + 1 {
                    if completed_upto < idx {
                        self.protocol_violation(
                            "Stage events skipped a stage or arrived before the previous stage completed",
                            worker_rx,
                        )
                        .await;
                        return;
                    }
                    if status != StageEventStatus::Running || progress != 0 {
                        self.protocol_violation(
                            "First event for a stage must be running at progress 0",
                            worker_rx,
                        )
                        .await;
                        return;
                    }
                } else if idx > last + 1 {
                    self.protocol_violation("Stage events skipped a stage", worker_rx)
                        .await;
                    return;
                }
            }
        }
        if late_event || duplicate_completed {
            tracing::warn!(
                run_id = %run_id,
                stage = stage.as_str(),
                status = ?status,
                progress,
                "merging duplicate or late stage event"
            );
        }
        let now = now_timestamp();
        let db_status = match status {
            StageEventStatus::Running => StageStatus::Running,
            StageEventStatus::Completed => StageStatus::Completed,
        };
        let update = StageUpdate {
            run_id: run_id.clone(),
            stage,
            status: db_status,
            progress: if db_status == StageStatus::Completed {
                100
            } else {
                progress
            },
            message,
            now,
        };
        match self.state.db.apply_stage(update).await {
            Ok(_) => {}
            Err(err) => {
                tracing::error!(error = %err, run_id = %run_id, "failed to persist stage update");
                let message = "Failed to persist stage progress";
                self.fail_active_run("internal_error", message, None, None)
                    .await;
                self.ping_next_at = Some(Instant::now() + self.timeouts().ping_interval);
                self.try_dispatch_next(worker_rx).await;
                return;
            }
        }
        if let Some(active) = self.active.as_mut() {
            active.first_stage_seen = true;
            if !late_event {
                active.last_stage_idx = Some(idx);
                if status == StageEventStatus::Completed {
                    active.completed_upto = active.completed_upto.max(idx + 1);
                }
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    async fn handle_done(
        &mut self,
        cmd_id: String,
        run_id: String,
        status: DoneStatus,
        error: Option<ErrorBody>,
        num_frames: Option<i64>,
        fps: Option<i64>,
        duration_ms: Option<i64>,
        artifacts: Option<ArtifactsPayload>,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) {
        let Some(active) = self.active.as_ref() else {
            tracing::warn!(run_id = %run_id, "discarding done event for inactive run");
            return;
        };
        if active.run_id != run_id {
            tracing::warn!(
                run_id = %run_id,
                active_run_id = %active.run_id,
                "discarding done event for non-active run"
            );
            return;
        }
        if active.cmd_id != cmd_id {
            self.protocol_violation("done event cmd_id does not match run command", worker_rx)
                .await;
            return;
        }
        let finished_at = now_timestamp();
        match status {
            DoneStatus::Succeeded => {
                let validation = self
                    .validate_done_succeeded(
                        &run_id,
                        &error,
                        num_frames,
                        fps,
                        duration_ms,
                        &artifacts,
                    )
                    .await;
                match validation {
                    Ok((num_frames, duration_ms, artifacts)) => {
                        let stages = match self.state.db.get_stages(&run_id).await {
                            Ok(stages) => stages,
                            Err(err) => {
                                tracing::error!(error = %err, run_id, "failed to load stages before done");
                                self.protocol_violation(
                                    "Failed to load stages before finalizing run",
                                    worker_rx,
                                )
                                .await;
                                return;
                            }
                        };
                        if stages
                            .iter()
                            .any(|s| s.status != StageStatus::Completed || s.progress != 100)
                        {
                            self.protocol_violation(
                                "Worker reported succeeded before completing all 5 stages",
                                worker_rx,
                            )
                            .await;
                            return;
                        }
                        let result = self
                            .state
                            .db
                            .finalize_succeeded(SuccessFinish {
                                run_id: run_id.clone(),
                                finished_at,
                                num_frames,
                                duration_ms,
                                glb_size: artifacts.glb.size_bytes,
                                glb_sha256: artifacts.glb.sha256.clone(),
                                npz_size: artifacts.npz.size_bytes,
                                npz_sha256: artifacts.npz.sha256.clone(),
                                worker_version: self.worker_status.worker_version.clone(),
                            })
                            .await;
                        match result {
                            Ok(Some(_)) => {
                                refresh_meta(&self.state, &run_id).await;
                                self.active = None;
                                self.state.runtime.set_active_run(None).await;
                                self.ping_next_at =
                                    Some(Instant::now() + self.timeouts().ping_interval);
                                self.ping_pending = None;
                                tracing::info!(run_id = %run_id, "run succeeded");
                                self.try_dispatch_next(worker_rx).await;
                            }
                            Ok(None) => {
                                tracing::warn!(run_id = %run_id, "ignoring duplicate done event");
                            }
                            Err(err) => {
                                tracing::error!(error = %err, run_id = %run_id, "failed to finalize succeeded run");
                                self.active = None;
                                self.state.runtime.set_active_run(None).await;
                                self.ping_next_at =
                                    Some(Instant::now() + self.timeouts().ping_interval);
                                self.try_dispatch_next(worker_rx).await;
                            }
                        }
                    }
                    Err(DoneValidationError::Artifact(message)) => {
                        tracing::error!(run_id = %run_id, message = %message, "artifact validation failed");
                        self.fail_active_run("artifact_missing", &message, None, None)
                            .await;
                        let worker_error = ErrorBody::new(
                            "worker_protocol_error",
                            format!("Artifact validation failed: {message}"),
                        );
                        self.terminate_worker_for_restart(worker_error, worker_rx)
                            .await;
                    }
                    Err(DoneValidationError::Protocol(message)) => {
                        self.protocol_violation(&message, worker_rx).await;
                    }
                }
            }
            DoneStatus::Failed => {
                let Some(error_body) = error else {
                    self.protocol_violation("done{failed} must include an error object", worker_rx)
                        .await;
                    return;
                };
                if error_body.code.trim().is_empty() {
                    self.protocol_violation("done{failed} error code must not be empty", worker_rx)
                        .await;
                    return;
                }
                if let Some(duration) = duration_ms {
                    if duration < 0 {
                        self.protocol_violation(
                            "done{failed} duration_ms must be non-negative",
                            worker_rx,
                        )
                        .await;
                        return;
                    }
                }
                let error_code = error_body.code.trim().to_string();
                let error_message = sanitize_message(&error_body.message);
                let result = self
                    .state
                    .db
                    .finalize_failed(FailureFinish {
                        run_id: run_id.clone(),
                        finished_at,
                        error_code: error_code.clone(),
                        error_message,
                        duration_ms,
                        num_frames,
                    })
                    .await;
                match result {
                    Ok(Some(_)) => {
                        refresh_meta(&self.state, &run_id).await;
                        self.active = None;
                        self.state.runtime.set_active_run(None).await;
                        self.ping_next_at = Some(Instant::now() + self.timeouts().ping_interval);
                        self.ping_pending = None;
                        tracing::warn!(run_id = %run_id, error_code = %error_code, "run failed by worker");
                        self.try_dispatch_next(worker_rx).await;
                    }
                    Ok(None) => {
                        tracing::warn!(run_id = %run_id, "ignoring duplicate done event");
                    }
                    Err(err) => {
                        tracing::error!(error = %err, run_id = %run_id, "failed to finalize failed run");
                        self.active = None;
                        self.state.runtime.set_active_run(None).await;
                        self.ping_next_at = Some(Instant::now() + self.timeouts().ping_interval);
                        self.try_dispatch_next(worker_rx).await;
                    }
                }
            }
            DoneStatus::Cancelled => {
                if let Some(duration) = duration_ms {
                    if duration < 0 {
                        self.protocol_violation(
                            "done{cancelled} duration_ms must be non-negative",
                            worker_rx,
                        )
                        .await;
                        return;
                    }
                }
                let result = self
                    .state
                    .db
                    .finalize_cancelled(CancelFinish {
                        run_id: run_id.clone(),
                        finished_at,
                        duration_ms,
                    })
                    .await;
                match result {
                    Ok(Some(_)) => {
                        refresh_meta(&self.state, &run_id).await;
                        self.active = None;
                        self.state.runtime.set_active_run(None).await;
                        self.ping_next_at = Some(Instant::now() + self.timeouts().ping_interval);
                        self.ping_pending = None;
                        tracing::info!(run_id = %run_id, "run cancelled");
                        self.try_dispatch_next(worker_rx).await;
                    }
                    Ok(None) => {
                        tracing::warn!(run_id = %run_id, "ignoring duplicate done event");
                    }
                    Err(err) => {
                        tracing::error!(error = %err, run_id = %run_id, "failed to finalize cancelled run");
                        self.active = None;
                        self.state.runtime.set_active_run(None).await;
                        self.ping_next_at = Some(Instant::now() + self.timeouts().ping_interval);
                        self.try_dispatch_next(worker_rx).await;
                    }
                }
            }
        }
    }

    async fn validate_done_succeeded(
        &self,
        run_id: &str,
        error: &Option<ErrorBody>,
        num_frames: Option<i64>,
        fps: Option<i64>,
        duration_ms: Option<i64>,
        artifacts: &Option<ArtifactsPayload>,
    ) -> Result<(i64, i64, ArtifactsPayload), DoneValidationError> {
        if error.is_some() {
            return Err(DoneValidationError::Protocol(
                "done{succeeded} must have error=null".to_string(),
            ));
        }
        if fps != Some(30) {
            return Err(DoneValidationError::Protocol(
                "done{succeeded} must have fps=30".to_string(),
            ));
        }
        let Some(num_frames) = num_frames else {
            return Err(DoneValidationError::Protocol(
                "done{succeeded} is missing num_frames".to_string(),
            ));
        };
        if num_frames < 1 {
            return Err(DoneValidationError::Protocol(
                "done{succeeded} num_frames must be >= 1".to_string(),
            ));
        }
        let Some(duration_ms) = duration_ms else {
            return Err(DoneValidationError::Protocol(
                "done{succeeded} is missing duration_ms".to_string(),
            ));
        };
        if duration_ms < 0 {
            return Err(DoneValidationError::Protocol(
                "done{succeeded} duration_ms must be non-negative".to_string(),
            ));
        }
        let Some(artifacts) = artifacts else {
            return Err(DoneValidationError::Protocol(
                "done{succeeded} is missing artifacts".to_string(),
            ));
        };
        validate_claim(&artifacts.glb, "motion.glb").map_err(DoneValidationError::Protocol)?;
        validate_claim(&artifacts.npz, "motion.npz").map_err(DoneValidationError::Protocol)?;
        let run_dir = self.state.config.run_dir(run_id);
        let glb_path = run_dir.join("motion.glb");
        let npz_path = run_dir.join("motion.npz");
        if let Err(reason) =
            verify_artifact(&glb_path, artifacts.glb.size_bytes, &artifacts.glb.sha256).await
        {
            return Err(DoneValidationError::Artifact(format!(
                "motion.glb: {reason}"
            )));
        }
        if let Err(reason) =
            verify_artifact(&npz_path, artifacts.npz.size_bytes, &artifacts.npz.sha256).await
        {
            return Err(DoneValidationError::Artifact(format!(
                "motion.npz: {reason}"
            )));
        }
        let mut normalized = artifacts.clone();
        normalized.glb.sha256 = normalized.glb.sha256.to_ascii_lowercase();
        normalized.npz.sha256 = normalized.npz.sha256.to_ascii_lowercase();
        Ok((num_frames, duration_ms, normalized))
    }

    async fn handle_worker_error(
        &mut self,
        cmd_id: Option<String>,
        run_id: Option<String>,
        code: String,
        message: String,
        fatal: bool,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) {
        let event_error = ErrorBody::new(&code, &message);
        let run_matches = self.active.as_ref().is_some_and(|active| {
            run_id.as_deref() == Some(active.run_id.as_str())
                || cmd_id.as_deref() == Some(active.cmd_id.as_str())
        });
        let cancel_matches = self
            .active
            .as_ref()
            .and_then(|active| active.cancel_cmd_id.as_deref())
            .is_some_and(|cancel_id| cmd_id.as_deref() == Some(cancel_id));
        let load_matches = self
            .load_cmd_id
            .as_deref()
            .is_some_and(|load_id| cmd_id.as_deref() == Some(load_id));
        if fatal {
            tracing::error!(code = %code, message = %message, "worker reported fatal error");
            if self.active.is_some() {
                let run_code = if code == "internal_error" {
                    "internal_error"
                } else {
                    "worker_protocol_error"
                };
                let run_message = format!("Worker error {code}: {message}");
                self.fail_active_run(run_code, &run_message, None, None)
                    .await;
            }
            self.terminate_worker_for_restart(event_error, worker_rx)
                .await;
            return;
        }
        if load_matches {
            if self.shutting_down.is_some() {
                tracing::info!(
                    code = %code,
                    message = %message,
                    "ignoring load error during shutdown"
                );
                return;
            }
            tracing::error!(code = %code, message = %message, "worker failed to load engine");
            self.schedule_load_retry(event_error).await;
            return;
        }
        if run_matches {
            tracing::error!(code = %code, message = %message, "worker rejected run command");
            let run_code = if code == "internal_error" {
                "internal_error"
            } else {
                "worker_protocol_error"
            };
            let run_message = format!("Worker rejected run command: {code}: {message}");
            self.fail_active_run(run_code, &run_message, None, None)
                .await;
            self.ping_next_at = Some(Instant::now() + self.timeouts().ping_interval);
            self.ping_pending = None;
            self.try_dispatch_next(worker_rx).await;
            return;
        }
        if cancel_matches {
            tracing::warn!(code = %code, "worker responded with error to cancel command");
            return;
        }
        tracing::warn!(code = %code, fatal, "ignoring worker error event");
    }

    async fn handle_worker_exit(
        &mut self,
        info: ExitInfo,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) -> bool {
        self.worker_handle.take();
        if self.shutting_down.is_some() {
            tracing::info!(status = %info.describe(), "worker exited during shutdown");
            *worker_rx = None;
            return self.finish_shutdown();
        }
        let previous_state = self.worker_status.state;
        let mut error_body = self.last_error.clone();
        if self.active.is_some() {
            let code = if info.success() {
                "worker_protocol_error"
            } else {
                "worker_crashed"
            };
            let message = if info.success() {
                "Worker exited without sending done (exit code 0)".to_string()
            } else {
                format!("Worker process exited unexpectedly ({})", info.describe())
            };
            self.fail_active_run(code, &message, None, None).await;
            error_body = Some(ErrorBody::new(code, message));
        }
        let error = error_body.unwrap_or_else(|| {
            let code = if info.success() {
                "worker_protocol_error"
            } else {
                "worker_crashed"
            };
            let message = if previous_state == WorkerState::Starting {
                format!("Worker exited before becoming ready ({})", info.describe())
            } else {
                format!("Worker process exited unexpectedly ({})", info.describe())
            };
            ErrorBody::new(code, message)
        });
        tracing::error!(
            code = %error.code,
            message = %error.message,
            "worker process exited"
        );
        self.last_error = Some(error.clone());
        self.schedule_backoff(error, worker_rx).await;
        true
    }

    async fn handle_channel_closed(
        &mut self,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) -> bool {
        if self.shutting_down.is_some() {
            *worker_rx = None;
            return self.finish_shutdown();
        }
        let message = "Worker event stream closed unexpectedly".to_string();
        if self.active.is_some() {
            self.fail_active_run("worker_crashed", &message, None, None)
                .await;
        }
        let error = ErrorBody::new("worker_crashed", message);
        self.terminate_worker_for_restart(error, worker_rx).await;
        true
    }

    async fn handle_deadlines(
        &mut self,
        worker_rx: &mut Option<mpsc::UnboundedReceiver<WorkerMsg>>,
    ) -> bool {
        let now = Instant::now();
        if let Some(shutdown) = self.shutting_down.as_ref() {
            if now >= shutdown.deadline {
                return self.on_shutdown_deadline(now).await;
            }
            return true;
        }
        if let Some(deadline) = self.ready_deadline {
            if now >= deadline {
                let message = format!(
                    "Worker did not become ready within {:?}",
                    self.timeouts().ready
                );
                tracing::error!(message = %message, "worker ready timeout");
                let error = ErrorBody::new("worker_timeout", message);
                self.terminate_worker_for_restart(error, worker_rx).await;
                return true;
            }
        }
        if let Some(pending) = self.ping_pending.as_ref() {
            if now >= pending.deadline {
                let message = format!(
                    "Worker did not respond to ping within {:?}",
                    self.timeouts().pong
                );
                tracing::error!(message = %message, "worker ping timeout");
                if self.active.is_some() {
                    self.fail_active_run("worker_timeout", &message, None, None)
                        .await;
                }
                let error = ErrorBody::new("worker_timeout", message);
                self.terminate_worker_for_restart(error, worker_rx).await;
                return true;
            }
        } else if let Some(next_ping) = self.ping_next_at {
            if now >= next_ping
                && self.shutting_down.is_none()
                && self.worker_status.state == WorkerState::Ready
                && self.active.is_none()
                && self.ping_pending.is_none()
            {
                if self.worker_handle.is_some() {
                    let cmd_id = self.next_cmd_id();
                    let handle = self.worker_handle.as_mut().unwrap();
                    match handle
                        .send_command(&Command::Ping {
                            protocol_version: PROTOCOL_VERSION,
                            cmd_id: cmd_id.clone(),
                        })
                        .await
                    {
                        Ok(()) => {
                            self.ping_pending = Some(PingPending {
                                cmd_id,
                                deadline: now + self.timeouts().pong,
                            });
                            self.ping_next_at = Some(now + self.timeouts().ping_interval);
                            tracing::debug!("sent ping to worker");
                        }
                        Err(err) => {
                            tracing::error!(error = %err, "failed to send ping to worker");
                            let error = ErrorBody::new(
                                "worker_crashed",
                                format!("Failed to send ping: {err}"),
                            );
                            self.terminate_worker_for_restart(error, worker_rx).await;
                        }
                    }
                    return true;
                } else {
                    self.ping_next_at = None;
                }
            }
        }
        let dispatch_timeout = {
            self.active.as_ref().and_then(|active| {
                if active.first_stage_seen {
                    None
                } else {
                    Some(active.dispatched_at + self.timeouts().dispatch)
                }
            })
        };
        if let Some(deadline) = dispatch_timeout {
            if now >= deadline {
                let message = format!(
                    "Worker did not emit the first stage within {:?}",
                    self.timeouts().dispatch
                );
                let run_id = self
                    .active
                    .as_ref()
                    .map(|active| active.run_id.clone())
                    .unwrap_or_default();
                tracing::error!(run_id = %run_id, message = %message, "dispatch timeout");
                self.fail_active_run("worker_timeout", &message, None, None)
                    .await;
                let error = ErrorBody::new("worker_timeout", message);
                self.terminate_worker_for_restart(error, worker_rx).await;
                return true;
            }
        }
        let cancel_deadline = self.active.as_ref().and_then(|active| {
            active
                .cancel_sent_at
                .map(|sent| (sent + self.timeouts().cancel, active.run_id.clone()))
        });
        if let Some((deadline, run_id)) = cancel_deadline {
            if now >= deadline {
                let message = format!(
                    "Worker did not confirm cancel within {:?}",
                    self.timeouts().cancel
                );
                tracing::error!(run_id = %run_id, message = %message, "cancel timeout");
                self.fail_active_cancelled_timeout(&run_id).await;
                let error = ErrorBody::new("worker_timeout", message);
                self.terminate_worker_for_restart(error, worker_rx).await;
                return true;
            }
        }
        if let Some(next_spawn) = self.next_spawn_at {
            if now >= next_spawn
                && self.shutting_down.is_none()
                && self.worker_handle.is_none()
                && !self.config_missing()
            {
                self.next_spawn_at = None;
                self.spawn_worker(worker_rx).await;
                return true;
            }
        }
        if let Some(deadline) = self.load_retry_at {
            if now >= deadline && self.shutting_down.is_none() {
                self.load_retry_at = None;
                if self.worker_handle.is_some()
                    && self.worker_status.state != WorkerState::Ready
                    && self.active.is_none()
                {
                    let cmd_id = self.next_cmd_id();
                    self.load_cmd_id = Some(cmd_id.clone());
                    self.ready_deadline = Some(now + self.timeouts().ready);
                    self.worker_status.state = WorkerState::Starting;
                    self.publish_worker().await;
                    let send_result = match self.worker_handle.as_mut() {
                        Some(handle) => {
                            handle
                                .send_command(&Command::Load {
                                    protocol_version: PROTOCOL_VERSION,
                                    cmd_id,
                                })
                                .await
                        }
                        None => Ok(()),
                    };
                    if let Err(err) = send_result {
                        let message = format!("Failed to send retry load command to worker: {err}");
                        tracing::error!(
                            error = %err,
                            "failed to send retry load command to worker"
                        );
                        let error = ErrorBody::new("worker_crashed", message);
                        self.terminate_worker_for_restart(error, worker_rx).await;
                    }
                    return true;
                }
            }
        }
        true
    }

    async fn on_shutdown_deadline(&mut self, now: Instant) -> bool {
        let phase = match self.shutting_down.as_ref() {
            Some(state) => match state.phase {
                ShutdownPhase::Grace => 0,
                ShutdownPhase::Term => 1,
                ShutdownPhase::Kill => 2,
            },
            None => return true,
        };
        match phase {
            0 => {
                tracing::warn!("worker did not exit after shutdown command; sending SIGTERM");
                if let Some(handle) = self.worker_handle.as_ref() {
                    handle.kill(libc::SIGTERM);
                }
                if let Some(state) = self.shutting_down.as_mut() {
                    state.phase = ShutdownPhase::Term;
                    state.deadline = now + self.state.config.timeouts.shutdown_term;
                }
                true
            }
            1 => {
                tracing::warn!("worker did not exit after SIGTERM; sending SIGKILL");
                if let Some(handle) = self.worker_handle.as_ref() {
                    handle.kill(libc::SIGKILL);
                }
                if let Some(state) = self.shutting_down.as_mut() {
                    state.phase = ShutdownPhase::Kill;
                    state.deadline = now + Duration::from_secs(2);
                }
                true
            }
            _ => {
                tracing::warn!("worker did not exit after SIGKILL; giving up");
                self.worker_handle.take();
                self.finish_shutdown()
            }
        }
    }
}

enum DoneValidationError {
    Protocol(String),
    Artifact(String),
}

fn validate_claim(claim: &ArtifactClaim, expected_file: &str) -> Result<(), String> {
    if claim.file != expected_file {
        return Err(format!(
            "artifact file must be {expected_file}, got {}",
            claim.file
        ));
    }
    if claim.size_bytes <= 0 {
        return Err(format!("{expected_file} size_bytes must be positive"));
    }
    let valid_sha =
        claim.sha256.len() == 64 && claim.sha256.chars().all(|ch| ch.is_ascii_hexdigit());
    if !valid_sha {
        return Err(format!("{expected_file} sha256 must be 64 hex characters"));
    }
    Ok(())
}

async fn verify_artifact(
    path: &std::path::Path,
    expected_size: i64,
    expected_sha: &str,
) -> Result<(), String> {
    let metadata = match tokio::fs::metadata(path).await {
        Ok(metadata) => metadata,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => {
            return Err("file is missing".to_string());
        }
        Err(err) => return Err(format!("cannot stat file: {err}")),
    };
    if metadata.len() as i64 != expected_size {
        return Err("size does not match done metadata".to_string());
    }
    let mut file = match tokio::fs::File::open(path).await {
        Ok(file) => file,
        Err(err) => return Err(format!("cannot open file: {err}")),
    };
    let mut hasher = Sha256::new();
    let mut buffer = [0u8; 64 * 1024];
    loop {
        let read = file
            .read(&mut buffer)
            .await
            .map_err(|err| format!("cannot read file: {err}"))?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read]);
    }
    if hex_string(&hasher.finalize()) != expected_sha.to_ascii_lowercase() {
        return Err("sha256 does not match done metadata".to_string());
    }
    Ok(())
}

pub(crate) async fn refresh_meta(state: &AppState, run_id: &str) {
    match state.db.get_run_row(run_id).await {
        Ok(Some(row)) => {
            let run_dir = state.config.run_dir(run_id);
            if let Err(err) = tokio::fs::create_dir_all(&run_dir).await {
                tracing::warn!(error = %err, run_id, "failed to create run directory for meta");
                return;
            }
            if let Err(err) = write_meta(&run_dir, &row).await {
                tracing::warn!(error = %err, run_id, "failed to rewrite meta.json");
            }
        }
        Ok(None) => {}
        Err(err) => {
            tracing::warn!(error = %err, run_id, "failed to load run for meta rewrite");
        }
    }
}

pub(crate) async fn load_detail(state: &AppState, run_id: &str) -> Result<RunDetail, ApiError> {
    state
        .db
        .get_run_detail(run_id)
        .await
        .map_err(|err| {
            tracing::error!(error = %err, run_id, "failed to load run detail");
            ApiError::internal("Failed to load run")
        })?
        .ok_or_else(ApiError::not_found)
}

async fn run(state: Arc<AppState>, mut control_rx: mpsc::UnboundedReceiver<ControlMsg>) {
    let mut orchestrator = Orchestrator::new(state).await;
    let mut worker_rx: Option<mpsc::UnboundedReceiver<WorkerMsg>> = None;
    if !orchestrator.config_missing() {
        orchestrator.spawn_worker(&mut worker_rx).await;
    }
    loop {
        let next_deadline = orchestrator.next_deadline();
        let sleep = async move {
            match next_deadline {
                Some(deadline) => tokio::time::sleep_until(deadline).await,
                None => std::future::pending::<()>().await,
            }
        };
        let has_worker_rx = worker_rx.is_some();
        let selected = {
            let control_fut = control_rx.recv();
            let worker_fut = async {
                match worker_rx.as_mut() {
                    Some(rx) => rx.recv().await,
                    None => std::future::pending::<Option<WorkerMsg>>().await,
                }
            };
            tokio::select! {
                message = control_fut => Selected::Control(message),
                message = worker_fut, if has_worker_rx => Selected::Worker(message),
                _ = sleep => Selected::Deadline,
            }
        };
        let keep_running = match selected {
            Selected::Control(Some(message)) => {
                orchestrator.handle_control(message, &mut worker_rx).await
            }
            Selected::Control(None) => orchestrator.begin_shutdown(None, &mut worker_rx).await,
            Selected::Worker(Some(message)) => {
                orchestrator
                    .handle_worker_msg(message, &mut worker_rx)
                    .await
            }
            Selected::Worker(None) => {
                worker_rx = None;
                orchestrator.handle_channel_closed(&mut worker_rx).await
            }
            Selected::Deadline => orchestrator.handle_deadlines(&mut worker_rx).await,
        };
        if !keep_running {
            break;
        }
    }
    if let Some(handle) = orchestrator.worker_handle.take() {
        handle.kill(libc::SIGKILL);
    }
    let _ = &mut control_rx;
}
