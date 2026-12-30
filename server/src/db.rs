use crate::error::{sanitize_message, sanitize_single_line, ErrorBody};
use crate::model::{
    ArtifactInfo, ArtifactsView, FixedParams, RunDetail, RunListResponse, RunStatus, RunSummary,
    StageName, StageStatus, StageView,
};
use sqlx::sqlite::{
    SqliteConnectOptions, SqliteJournalMode, SqlitePoolOptions, SqliteRow, SqliteSynchronous,
};
use sqlx::{Row, Sqlite, SqlitePool, Transaction};
use std::fmt;
use std::path::Path;
use std::time::Duration;

#[derive(Debug)]
pub enum DbError {
    Sqlx(sqlx::Error),
    Migrate(sqlx::migrate::MigrateError),
    Io(std::io::Error),
}

impl fmt::Display for DbError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            DbError::Sqlx(err) => write!(f, "sqlite error: {err}"),
            DbError::Migrate(err) => write!(f, "migration error: {err}"),
            DbError::Io(err) => write!(f, "io error: {err}"),
        }
    }
}

impl std::error::Error for DbError {}

impl From<sqlx::Error> for DbError {
    fn from(value: sqlx::Error) -> Self {
        DbError::Sqlx(value)
    }
}

impl From<sqlx::migrate::MigrateError> for DbError {
    fn from(value: sqlx::migrate::MigrateError) -> Self {
        DbError::Migrate(value)
    }
}

impl From<std::io::Error> for DbError {
    fn from(value: std::io::Error) -> Self {
        DbError::Io(value)
    }
}

#[derive(Debug, Clone)]
pub struct Db {
    pool: SqlitePool,
}

#[derive(Debug, Clone)]
pub struct NewRun {
    pub id: String,
    pub filename: String,
    pub video_stem: String,
    pub input_ext: String,
    pub input_sha256: String,
    pub size_bytes: i64,
    pub created_at: String,
    pub params_json: String,
}

#[derive(Debug, Clone)]
pub struct StageUpdate {
    pub run_id: String,
    pub stage: StageName,
    pub status: StageStatus,
    pub progress: i64,
    pub message: String,
    pub now: String,
}

#[derive(Debug, Clone)]
pub struct SuccessFinish {
    pub run_id: String,
    pub finished_at: String,
    pub num_frames: i64,
    pub duration_ms: i64,
    pub glb_size: i64,
    pub glb_sha256: String,
    pub npz_size: i64,
    pub npz_sha256: String,
    pub worker_version: Option<String>,
}

#[derive(Debug, Clone)]
pub struct FailureFinish {
    pub run_id: String,
    pub finished_at: String,
    pub error_code: String,
    pub error_message: String,
    pub duration_ms: Option<i64>,
    pub num_frames: Option<i64>,
}

#[derive(Debug, Clone)]
pub struct CancelFinish {
    pub run_id: String,
    pub finished_at: String,
    pub duration_ms: Option<i64>,
}

enum TerminalFinish {
    Succeeded(SuccessFinish),
    Failed(FailureFinish),
    Cancelled(CancelFinish),
}

#[derive(Debug, Clone)]
pub struct RunRow {
    pub id: String,
    pub filename: String,
    pub video_stem: String,
    pub input_ext: String,
    pub input_sha256: String,
    pub size_bytes: i64,
    pub status: RunStatus,
    pub stage: Option<StageName>,
    pub progress: i64,
    pub cancel_requested: bool,
    pub error_code: Option<String>,
    pub error_message: Option<String>,
    pub created_at: String,
    pub started_at: Option<String>,
    pub finished_at: Option<String>,
    pub num_frames: Option<i64>,
    pub fps: i64,
    pub duration_ms: Option<i64>,
    pub camera_backend: Option<String>,
    pub params_json: String,
    pub glb_size: Option<i64>,
    pub glb_sha256: Option<String>,
    pub npz_size: Option<i64>,
    pub npz_sha256: Option<String>,
    pub worker_version: Option<String>,
}

impl RunRow {
    pub fn params(&self) -> FixedParams {
        serde_json::from_str(&self.params_json).unwrap_or_default()
    }

    pub fn error(&self) -> Option<ErrorBody> {
        match (&self.error_code, &self.error_message) {
            (Some(code), Some(message)) => Some(ErrorBody {
                code: code.clone(),
                message: message.clone(),
            }),
            _ => None,
        }
    }

    pub fn summary(&self) -> RunSummary {
        RunSummary {
            id: self.id.clone(),
            filename: self.filename.clone(),
            video_stem: self.video_stem.clone(),
            status: self.status,
            stage: self.stage,
            progress: self.progress,
            cancel_requested: self.cancel_requested,
            error: if self.status == RunStatus::Failed {
                self.error()
            } else {
                None
            },
            created_at: self.created_at.clone(),
            started_at: self.started_at.clone(),
            finished_at: self.finished_at.clone(),
            num_frames: self.num_frames,
            fps: self.fps,
            duration_ms: self.duration_ms,
            camera_backend: self.camera_backend.clone(),
            artifacts: ArtifactsView {
                glb: ArtifactInfo::from_parts(self.glb_size, self.glb_sha256.clone()),
                npz: ArtifactInfo::from_parts(self.npz_size, self.npz_sha256.clone()),
            },
        }
    }

    pub fn detail(&self, stages: Vec<StageView>) -> RunDetail {
        RunDetail {
            summary: self.summary(),
            params: self.params(),
            stages,
        }
    }
}

const RUN_COLUMNS: &str = "id, filename, video_stem, input_ext, input_sha256, size_bytes, \
    status, stage, progress, cancel_requested, error_code, error_message, created_at, \
    started_at, finished_at, num_frames, fps, duration_ms, camera_backend, params_json, \
    glb_size, glb_sha256, npz_size, npz_sha256, worker_version";

fn decode_err(message: impl Into<String>) -> sqlx::Error {
    sqlx::Error::Decode(Box::new(std::io::Error::new(
        std::io::ErrorKind::InvalidData,
        message.into(),
    )))
}

fn parse_status(value: &str) -> Result<RunStatus, sqlx::Error> {
    RunStatus::parse(value).ok_or_else(|| decode_err(format!("invalid run status {value}")))
}

fn parse_stage_name(value: &str) -> Result<StageName, sqlx::Error> {
    StageName::parse(value).ok_or_else(|| decode_err(format!("invalid stage name {value}")))
}

fn parse_stage_status(value: &str) -> Result<StageStatus, sqlx::Error> {
    StageStatus::parse(value).ok_or_else(|| decode_err(format!("invalid stage status {value}")))
}

fn row_to_run(row: &SqliteRow) -> Result<RunRow, sqlx::Error> {
    let status_str: String = row.try_get("status")?;
    let stage_str: Option<String> = row.try_get("stage")?;
    let cancel_i: i64 = row.try_get("cancel_requested")?;
    Ok(RunRow {
        id: row.try_get("id")?,
        filename: row.try_get("filename")?,
        video_stem: row.try_get("video_stem")?,
        input_ext: row.try_get("input_ext")?,
        input_sha256: row.try_get("input_sha256")?,
        size_bytes: row.try_get("size_bytes")?,
        status: parse_status(&status_str)?,
        stage: match stage_str {
            Some(value) => Some(parse_stage_name(&value)?),
            None => None,
        },
        progress: row.try_get("progress")?,
        cancel_requested: cancel_i != 0,
        error_code: row.try_get("error_code")?,
        error_message: row.try_get("error_message")?,
        created_at: row.try_get("created_at")?,
        started_at: row.try_get("started_at")?,
        finished_at: row.try_get("finished_at")?,
        num_frames: row.try_get("num_frames")?,
        fps: row.try_get("fps")?,
        duration_ms: row.try_get("duration_ms")?,
        camera_backend: row.try_get("camera_backend")?,
        params_json: row.try_get("params_json")?,
        glb_size: row.try_get("glb_size")?,
        glb_sha256: row.try_get("glb_sha256")?,
        npz_size: row.try_get("npz_size")?,
        npz_sha256: row.try_get("npz_sha256")?,
        worker_version: row.try_get("worker_version")?,
    })
}

fn row_to_stage(row: &SqliteRow) -> Result<StageView, sqlx::Error> {
    let name: String = row.try_get("name")?;
    let status: String = row.try_get("status")?;
    Ok(StageView {
        name: parse_stage_name(&name)?,
        status: parse_stage_status(&status)?,
        progress: row.try_get("progress")?,
        message: row.try_get("message")?,
        started_at: row.try_get("started_at")?,
        finished_at: row.try_get("finished_at")?,
    })
}

async fn fetch_stages(
    tx: &mut Transaction<'_, Sqlite>,
    run_id: &str,
) -> Result<Vec<StageView>, sqlx::Error> {
    let rows = sqlx::query(
        "SELECT name, status, progress, message, started_at, finished_at \
         FROM run_stages WHERE run_id = ? ORDER BY position",
    )
    .bind(run_id)
    .fetch_all(&mut **tx)
    .await?;
    rows.iter().map(row_to_stage).collect()
}

async fn fetch_run(tx: &mut Transaction<'_, Sqlite>, run_id: &str) -> Result<RunRow, sqlx::Error> {
    let sql = format!("SELECT {RUN_COLUMNS} FROM runs WHERE id = ?");
    let row = sqlx::query(&sql).bind(run_id).fetch_one(&mut **tx).await?;
    row_to_run(&row)
}

fn failure_stage(stages: &[StageView]) -> Option<StageName> {
    if let Some(stage) = stages
        .iter()
        .rev()
        .find(|stage| stage.status == StageStatus::Running)
    {
        return Some(stage.name);
    }
    if let Some(stage) = stages
        .iter()
        .find(|stage| stage.status == StageStatus::Pending)
    {
        return Some(stage.name);
    }
    stages
        .iter()
        .rev()
        .find(|stage| stage.status == StageStatus::Completed)
        .map(|stage| stage.name)
}

impl Db {
    pub async fn connect_and_migrate(db_path: &Path) -> Result<Self, DbError> {
        if let Some(parent) = db_path.parent() {
            if !parent.as_os_str().is_empty() {
                std::fs::create_dir_all(parent)?;
            }
        }
        let options = SqliteConnectOptions::new()
            .filename(db_path)
            .create_if_missing(true)
            .journal_mode(SqliteJournalMode::Wal)
            .foreign_keys(true)
            .busy_timeout(Duration::from_millis(5000))
            .synchronous(SqliteSynchronous::Normal);
        let pool = SqlitePoolOptions::new()
            .max_connections(8)
            .connect_with(options)
            .await?;
        sqlx::migrate!("./migrations").run(&pool).await?;
        Ok(Self { pool })
    }

    pub fn pool(&self) -> &SqlitePool {
        &self.pool
    }

    pub async fn insert_run(&self, new: &NewRun) -> Result<(), sqlx::Error> {
        let mut tx = self.pool.begin_with("BEGIN IMMEDIATE").await?;
        sqlx::query(
            "INSERT INTO runs (id, filename, video_stem, input_ext, input_sha256, size_bytes, \
             status, progress, cancel_requested, created_at, fps, params_json) \
             VALUES (?, ?, ?, ?, ?, ?, 'queued', 0, 0, ?, 30, ?)",
        )
        .bind(&new.id)
        .bind(&new.filename)
        .bind(&new.video_stem)
        .bind(&new.input_ext)
        .bind(&new.input_sha256)
        .bind(new.size_bytes)
        .bind(&new.created_at)
        .bind(&new.params_json)
        .execute(&mut *tx)
        .await?;
        for (position, stage) in StageName::ALL.iter().enumerate() {
            sqlx::query(
                "INSERT INTO run_stages (run_id, name, position, status, progress, message) \
                 VALUES (?, ?, ?, 'pending', 0, '')",
            )
            .bind(&new.id)
            .bind(stage.as_str())
            .bind(position as i64)
            .execute(&mut *tx)
            .await?;
        }
        tx.commit().await
    }

    pub async fn get_run_row(&self, id: &str) -> Result<Option<RunRow>, sqlx::Error> {
        let sql = format!("SELECT {RUN_COLUMNS} FROM runs WHERE id = ?");
        let row = sqlx::query(&sql)
            .bind(id)
            .fetch_optional(&self.pool)
            .await?;
        row.as_ref().map(row_to_run).transpose()
    }

    pub async fn get_stages(&self, id: &str) -> Result<Vec<StageView>, sqlx::Error> {
        let rows = sqlx::query(
            "SELECT name, status, progress, message, started_at, finished_at \
             FROM run_stages WHERE run_id = ? ORDER BY position",
        )
        .bind(id)
        .fetch_all(&self.pool)
        .await?;
        rows.iter().map(row_to_stage).collect()
    }

    pub async fn get_run_detail(&self, id: &str) -> Result<Option<RunDetail>, sqlx::Error> {
        if uuid::Uuid::parse_str(id).is_err() {
            return Ok(None);
        }
        let mut tx = self.pool.begin().await?;
        let sql = format!("SELECT {RUN_COLUMNS} FROM runs WHERE id = ?");
        let row = sqlx::query(&sql).bind(id).fetch_optional(&mut *tx).await?;
        let Some(row) = row else {
            tx.commit().await?;
            return Ok(None);
        };
        let run = row_to_run(&row)?;
        let stage_rows = sqlx::query(
            "SELECT name, status, progress, message, started_at, finished_at \
             FROM run_stages WHERE run_id = ? ORDER BY position",
        )
        .bind(id)
        .fetch_all(&mut *tx)
        .await?;
        let stages = stage_rows
            .iter()
            .map(row_to_stage)
            .collect::<Result<Vec<_>, _>>()?;
        tx.commit().await?;
        Ok(Some(run.detail(stages)))
    }

    pub async fn list_runs(&self, limit: i64, offset: i64) -> Result<RunListResponse, sqlx::Error> {
        let mut tx = self.pool.begin().await?;
        let sql = format!(
            "SELECT {RUN_COLUMNS} FROM runs ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?"
        );
        let rows = sqlx::query(&sql)
            .bind(limit)
            .bind(offset)
            .fetch_all(&mut *tx)
            .await?;
        let runs = rows
            .iter()
            .map(row_to_run)
            .collect::<Result<Vec<_>, _>>()?
            .into_iter()
            .map(|row| row.summary())
            .collect();
        let total: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM runs")
            .fetch_one(&mut *tx)
            .await?;
        tx.commit().await?;
        Ok(RunListResponse {
            runs,
            total,
            limit,
            offset,
        })
    }

    pub async fn count_queued(&self) -> Result<i64, sqlx::Error> {
        sqlx::query_scalar("SELECT COUNT(*) FROM runs WHERE status = 'queued'")
            .fetch_one(&self.pool)
            .await
    }

    pub async fn oldest_queued(&self) -> Result<Option<RunRow>, sqlx::Error> {
        let sql = format!(
            "SELECT {RUN_COLUMNS} FROM runs WHERE status = 'queued' \
             ORDER BY created_at ASC, id ASC LIMIT 1"
        );
        let row = sqlx::query(&sql).fetch_optional(&self.pool).await?;
        row.as_ref().map(row_to_run).transpose()
    }

    pub async fn mark_running(
        &self,
        id: &str,
        started_at: &str,
        camera_backend: Option<&str>,
        worker_version: Option<&str>,
    ) -> Result<bool, sqlx::Error> {
        let result = sqlx::query(
            "UPDATE runs SET status = 'running', started_at = ?, camera_backend = ?, \
             worker_version = ? WHERE id = ? AND status = 'queued'",
        )
        .bind(started_at)
        .bind(camera_backend)
        .bind(worker_version)
        .bind(id)
        .execute(&self.pool)
        .await?;
        Ok(result.rows_affected() > 0)
    }

    pub async fn cancel_queued(&self, id: &str, finished_at: &str) -> Result<bool, sqlx::Error> {
        let result = sqlx::query(
            "UPDATE runs SET status = 'cancelled', cancel_requested = 1, finished_at = ? \
             WHERE id = ? AND status = 'queued'",
        )
        .bind(finished_at)
        .bind(id)
        .execute(&self.pool)
        .await?;
        Ok(result.rows_affected() > 0)
    }

    pub async fn set_cancel_requested(&self, id: &str) -> Result<bool, sqlx::Error> {
        let result =
            sqlx::query("UPDATE runs SET cancel_requested = 1 WHERE id = ? AND status = 'running'")
                .bind(id)
                .execute(&self.pool)
                .await?;
        Ok(result.rows_affected() > 0)
    }

    pub async fn apply_stage(&self, update: StageUpdate) -> Result<RunRow, sqlx::Error> {
        let mut tx = self.pool.begin_with("BEGIN IMMEDIATE").await?;
        let mut stages = fetch_stages(&mut tx, &update.run_id).await?;
        if stages.is_empty() {
            return Err(sqlx::Error::RowNotFound);
        }
        let target = stages
            .iter_mut()
            .find(|stage| stage.name == update.stage)
            .ok_or(sqlx::Error::RowNotFound)?;
        let now = update.now.clone();
        let message = sanitize_single_line(&update.message);
        match update.status {
            StageStatus::Completed => {
                target.progress = 100;
                target.status = StageStatus::Completed;
                if target.started_at.is_none() {
                    target.started_at = Some(now.clone());
                }
                if target.finished_at.is_none() {
                    target.finished_at = Some(now.clone());
                }
                target.message = message;
            }
            StageStatus::Running => {
                if target.status == StageStatus::Completed {
                    target.message = message;
                } else {
                    let next_progress = target.progress.max(update.progress).clamp(0, 99);
                    target.progress = next_progress;
                    target.status = StageStatus::Running;
                    if target.started_at.is_none() {
                        target.started_at = Some(now.clone());
                    }
                    target.finished_at = None;
                    target.message = message;
                }
            }
            other => {
                target.status = other;
                target.progress = update.progress.clamp(0, 100);
                target.message = message;
            }
        }
        sqlx::query(
            "UPDATE run_stages SET status = ?, progress = ?, message = ?, started_at = ?, \
             finished_at = ? WHERE run_id = ? AND name = ?",
        )
        .bind(target.status.as_str())
        .bind(target.progress)
        .bind(&target.message)
        .bind(&target.started_at)
        .bind(&target.finished_at)
        .bind(&update.run_id)
        .bind(update.stage.as_str())
        .execute(&mut *tx)
        .await?;
        let latest_stage = stages
            .iter()
            .rev()
            .find(|stage| stage.status != StageStatus::Pending)
            .map(|stage| stage.name)
            .unwrap_or(update.stage);
        let total: i64 = stages.iter().map(|s| s.progress).sum();
        let run_progress = (total / 5).clamp(0, 100);
        sqlx::query("UPDATE runs SET stage = ?, progress = MAX(progress, ?) WHERE id = ?")
            .bind(latest_stage.as_str())
            .bind(run_progress)
            .bind(&update.run_id)
            .execute(&mut *tx)
            .await?;
        let run = fetch_run(&mut tx, &update.run_id).await?;
        tx.commit().await?;
        Ok(run)
    }

    pub async fn finalize_succeeded(
        &self,
        finish: SuccessFinish,
    ) -> Result<Option<RunRow>, sqlx::Error> {
        self.finalize(TerminalFinish::Succeeded(finish)).await
    }

    pub async fn finalize_failed(
        &self,
        finish: FailureFinish,
    ) -> Result<Option<RunRow>, sqlx::Error> {
        self.finalize(TerminalFinish::Failed(finish)).await
    }

    pub async fn finalize_cancelled(
        &self,
        finish: CancelFinish,
    ) -> Result<Option<RunRow>, sqlx::Error> {
        self.finalize(TerminalFinish::Cancelled(finish)).await
    }

    async fn finalize(&self, finish: TerminalFinish) -> Result<Option<RunRow>, sqlx::Error> {
        let run_id = match &finish {
            TerminalFinish::Succeeded(finish) => finish.run_id.clone(),
            TerminalFinish::Failed(finish) => finish.run_id.clone(),
            TerminalFinish::Cancelled(finish) => finish.run_id.clone(),
        };
        let mut tx = self.pool.begin_with("BEGIN IMMEDIATE").await?;
        let affected = match finish {
            TerminalFinish::Succeeded(finish) => {
                let result = sqlx::query(
                    "UPDATE runs SET status = 'succeeded', progress = 100, stage = 'glb_export', \
                     finished_at = ?, num_frames = ?, duration_ms = ?, glb_size = ?, glb_sha256 = ?, \
                     npz_size = ?, npz_sha256 = ?, worker_version = COALESCE(?, worker_version), \
                     error_code = NULL, error_message = NULL, cancel_requested = 0 \
                     WHERE id = ? AND status = 'running'",
                )
                .bind(&finish.finished_at)
                .bind(finish.num_frames)
                .bind(finish.duration_ms)
                .bind(finish.glb_size)
                .bind(&finish.glb_sha256)
                .bind(finish.npz_size)
                .bind(&finish.npz_sha256)
                .bind(&finish.worker_version)
                .bind(&finish.run_id)
                .execute(&mut *tx)
                .await?;
                if result.rows_affected() > 0 {
                    sqlx::query(
                        "UPDATE run_stages SET status = 'completed', progress = 100, \
                         started_at = COALESCE(started_at, ?), finished_at = COALESCE(finished_at, ?) \
                         WHERE run_id = ?",
                    )
                    .bind(&finish.finished_at)
                    .bind(&finish.finished_at)
                    .bind(&finish.run_id)
                    .execute(&mut *tx)
                    .await?;
                }
                result.rows_affected()
            }
            TerminalFinish::Failed(finish) => {
                let stages = fetch_stages(&mut tx, &finish.run_id).await?;
                let failed_stage = failure_stage(&stages);
                if let Some(stage) = failed_stage {
                    sqlx::query(
                        "UPDATE run_stages SET status = 'failed', \
                         started_at = COALESCE(started_at, ?), finished_at = ? \
                         WHERE run_id = ? AND name = ?",
                    )
                    .bind(&finish.finished_at)
                    .bind(&finish.finished_at)
                    .bind(&finish.run_id)
                    .bind(stage.as_str())
                    .execute(&mut *tx)
                    .await?;
                }
                let message = sanitize_message(&finish.error_message);
                let result = sqlx::query(
                    "UPDATE runs SET status = 'failed', stage = COALESCE(?, stage), \
                     error_code = ?, error_message = ?, \
                     finished_at = ?, duration_ms = COALESCE(?, duration_ms), \
                     num_frames = COALESCE(?, num_frames), cancel_requested = 0 \
                     WHERE id = ? AND status NOT IN ('succeeded','failed','cancelled')",
                )
                .bind(failed_stage.map(StageName::as_str))
                .bind(&finish.error_code)
                .bind(&message)
                .bind(&finish.finished_at)
                .bind(finish.duration_ms)
                .bind(finish.num_frames)
                .bind(&finish.run_id)
                .execute(&mut *tx)
                .await?;
                result.rows_affected()
            }
            TerminalFinish::Cancelled(finish) => {
                let stages = fetch_stages(&mut tx, &finish.run_id).await?;
                if let Some(stage) = stages
                    .iter()
                    .rev()
                    .find(|stage| stage.status == StageStatus::Running)
                {
                    sqlx::query(
                        "UPDATE run_stages SET status = 'cancelled', \
                         started_at = COALESCE(started_at, ?), finished_at = ? \
                         WHERE run_id = ? AND name = ?",
                    )
                    .bind(&finish.finished_at)
                    .bind(&finish.finished_at)
                    .bind(&finish.run_id)
                    .bind(stage.name.as_str())
                    .execute(&mut *tx)
                    .await?;
                }
                let result = sqlx::query(
                    "UPDATE runs SET status = 'cancelled', cancel_requested = 1, finished_at = ?, \
                     duration_ms = COALESCE(?, duration_ms), error_code = NULL, error_message = NULL \
                     WHERE id = ? AND status NOT IN ('succeeded','failed','cancelled')",
                )
                .bind(&finish.finished_at)
                .bind(finish.duration_ms)
                .bind(&finish.run_id)
                .execute(&mut *tx)
                .await?;
                result.rows_affected()
            }
        };
        if affected == 0 {
            return Ok(None);
        }
        let run = fetch_run(&mut tx, &run_id).await?;
        tx.commit().await?;
        Ok(Some(run))
    }

    pub async fn recover_interrupted_runs(&self, now: &str) -> Result<Vec<RunRow>, sqlx::Error> {
        let mut tx = self.pool.begin_with("BEGIN IMMEDIATE").await?;
        let ids: Vec<String> = sqlx::query_scalar(
            "SELECT id FROM runs WHERE status IN ('queued','running') ORDER BY created_at ASC, id ASC",
        )
        .fetch_all(&mut *tx)
        .await?;
        if ids.is_empty() {
            tx.commit().await?;
            return Ok(Vec::new());
        }
        sqlx::query(
            "UPDATE run_stages SET status = 'failed', finished_at = ? \
             WHERE status = 'running' \
               AND run_id IN (SELECT id FROM runs WHERE status IN ('queued','running'))",
        )
        .bind(now)
        .execute(&mut *tx)
        .await?;
        sqlx::query(
            "UPDATE runs SET status = 'failed', error_code = 'server_restarted', \
             error_message = 'Server restarted before this run finished.', \
             finished_at = ?, cancel_requested = 0 \
             WHERE status IN ('queued','running')",
        )
        .bind(now)
        .execute(&mut *tx)
        .await?;
        let mut recovered = Vec::with_capacity(ids.len());
        for id in ids {
            let sql = format!("SELECT {RUN_COLUMNS} FROM runs WHERE id = ?");
            let row = sqlx::query(&sql).bind(&id).fetch_one(&mut *tx).await?;
            recovered.push(row_to_run(&row)?);
        }
        tx.commit().await?;
        Ok(recovered)
    }

    pub async fn delete_run(&self, id: &str) -> Result<bool, sqlx::Error> {
        let result = sqlx::query("DELETE FROM runs WHERE id = ?")
            .bind(id)
            .execute(&self.pool)
            .await?;
        Ok(result.rows_affected() > 0)
    }
}
