use crate::db::NewRun;
use crate::error::{ApiError, JSON_CONTENT_TYPE};
use crate::meta::write_meta;
use crate::model::{
    basename, hex_string, input_extension, now_timestamp, validate_filename, video_stem,
    FixedParams, RunDetail, RunStatus,
};
use crate::state::{AppState, ControlMsg, WorkerState};
use axum::body::Body;
use axum::extract::multipart::{Multipart, MultipartError};
use axum::extract::rejection::{PathRejection, QueryRejection};
use axum::extract::{FromRequest, Path, Query, Request, State};
use axum::http::header::{
    CACHE_CONTROL, CONTENT_DISPOSITION, CONTENT_LENGTH, CONTENT_TYPE, LOCATION,
};
use axum::http::{HeaderValue, Method, StatusCode};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::path::{Path as FsPath, PathBuf};
use std::sync::Arc;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio_util::io::ReaderStream;
use tower_http::cors::{AllowOrigin, CorsLayer};
use tower_http::limit::RequestBodyLimitLayer;
use tower_http::services::{ServeDir, ServeFile};
use tower_http::timeout::TimeoutLayer;

pub fn build_router(state: Arc<AppState>) -> Router {
    let max_body = state.config.max_request_body_bytes as usize;
    let request_timeout = state.config.timeouts.request_timeout;

    let api = Router::new()
        .route("/health", get(health))
        .route("/runs", post(create_run).get(list_runs))
        .route("/runs/{id}", get(get_run).delete(delete_run))
        .route("/runs/{id}/cancel", post(cancel_run))
        .route("/runs/{id}/artifact/glb", get(get_glb))
        .route("/runs/{id}/artifact/npz", get(get_npz))
        .route("/runs/{id}/preview", get(get_preview))
        .fallback(api_not_found)
        .method_not_allowed_fallback(api_method_not_allowed)
        .with_state(state.clone());

    let router = Router::new().nest("/api", api);
    let router = if state.config.web_dist.is_dir() {
        let dist = state.config.web_dist.clone();
        let index = dist.join("index.html");
        router.fallback_service(ServeDir::new(dist).fallback(ServeFile::new(index)))
    } else {
        router.fallback(static_not_found)
    };

    let cors = CorsLayer::new()
        .allow_origin(AllowOrigin::list([
            HeaderValue::from_static("http://localhost:5173"),
            HeaderValue::from_static("http://127.0.0.1:5173"),
        ]))
        .allow_methods([Method::GET, Method::POST, Method::DELETE, Method::OPTIONS])
        .allow_headers([CONTENT_TYPE]);

    router
        .layer(axum::extract::DefaultBodyLimit::max(max_body))
        .layer(TimeoutLayer::with_status_code(
            StatusCode::REQUEST_TIMEOUT,
            request_timeout,
        ))
        .layer(RequestBodyLimitLayer::new(max_body))
        .layer(middleware::from_fn(normalize_responses))
        .layer(middleware::from_fn_with_state(
            state,
            reject_upload_when_worker_unavailable,
        ))
        .layer(cors)
}

async fn reject_upload_when_worker_unavailable(
    State(state): State<Arc<AppState>>,
    request: Request,
    next: Next,
) -> Response {
    if request.method() == Method::POST && request.uri().path() == "/api/runs" {
        let worker = state.runtime.worker_status().await;
        if worker.state != WorkerState::Ready {
            return ApiError::worker_unavailable(worker.state.as_str()).into_response();
        }
    }
    next.run(request).await
}

async fn static_not_found() -> Response {
    (StatusCode::NOT_FOUND, "Not Found").into_response()
}

async fn api_not_found() -> ApiError {
    ApiError::not_found()
}

async fn api_method_not_allowed() -> ApiError {
    ApiError::new(
        StatusCode::METHOD_NOT_ALLOWED,
        "invalid_request",
        "Method not allowed",
    )
}

async fn normalize_responses(request: Request, next: Next) -> Response {
    let mut response = next.run(request).await;
    if response.status() == StatusCode::REQUEST_TIMEOUT {
        return ApiError::internal("Request timed out").into_response();
    }
    if response.status() == StatusCode::PAYLOAD_TOO_LARGE {
        let is_json = response
            .headers()
            .get(CONTENT_TYPE)
            .and_then(|value| value.to_str().ok())
            .is_some_and(|value| value.starts_with("application/json"));
        if !is_json {
            return ApiError::payload_too_large("Request exceeds the 501 MiB limit")
                .into_response();
        }
    }
    let is_plain_json = response
        .headers()
        .get(CONTENT_TYPE)
        .and_then(|value| value.to_str().ok())
        .is_some_and(|value| value == "application/json");
    if is_plain_json {
        response
            .headers_mut()
            .insert(CONTENT_TYPE, HeaderValue::from_static(JSON_CONTENT_TYPE));
    }
    response
}

fn json_response<T: serde::Serialize>(value: T) -> Response {
    let mut response = Json(value).into_response();
    response
        .headers_mut()
        .insert(CONTENT_TYPE, HeaderValue::from_static(JSON_CONTENT_TYPE));
    response
}

fn path_id(path: Result<Path<String>, PathRejection>) -> Result<String, ApiError> {
    path.map(|Path(id)| id).map_err(|_| ApiError::not_found())
}

async fn health(State(state): State<Arc<AppState>>) -> Response {
    json_response(state.health().await)
}

#[derive(Debug, Deserialize, Default)]
struct ListQuery {
    limit: Option<String>,
    offset: Option<String>,
}

fn parse_query_int(value: Option<&str>, default: i64, name: &str) -> Result<i64, ApiError> {
    let Some(raw) = value else {
        return Ok(default);
    };
    if raw.is_empty() || !raw.chars().all(|ch| ch.is_ascii_digit()) {
        return Err(ApiError::invalid_query(format!(
            "Query parameter {name} must be a non-negative integer"
        )));
    }
    raw.parse::<i64>()
        .map_err(|_| ApiError::invalid_query(format!("Query parameter {name} is out of range")))
}

async fn list_runs(
    State(state): State<Arc<AppState>>,
    query: Result<Query<ListQuery>, QueryRejection>,
) -> Result<Response, ApiError> {
    let Query(query) = query.map_err(|_| ApiError::invalid_query("Malformed query string"))?;
    let limit = parse_query_int(query.limit.as_deref(), 50, "limit")?;
    if !(1..=200).contains(&limit) {
        return Err(ApiError::invalid_query(
            "Query parameter limit must be between 1 and 200",
        ));
    }
    let offset = parse_query_int(query.offset.as_deref(), 0, "offset")?;
    if offset < 0 {
        return Err(ApiError::invalid_query(
            "Query parameter offset must be non-negative",
        ));
    }
    let response = state.db.list_runs(limit, offset).await.map_err(|err| {
        tracing::error!(error = %err, "failed to list runs");
        ApiError::internal("Failed to list runs")
    })?;
    Ok(json_response(response))
}

async fn get_run(
    State(state): State<Arc<AppState>>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Response, ApiError> {
    let id = path_id(path)?;
    let detail = state
        .db
        .get_run_detail(&id)
        .await
        .map_err(|err| {
            tracing::error!(error = %err, "failed to load run");
            ApiError::internal("Failed to load run")
        })?
        .ok_or_else(ApiError::not_found)?;
    Ok(json_response(detail))
}

struct SavedUpload {
    id: String,
    filename: String,
    video_stem: String,
    ext: String,
    sha256: String,
    size_bytes: i64,
    created_at: String,
    run_dir: PathBuf,
}

async fn cleanup_dir(dir: Option<PathBuf>) {
    if let Some(dir) = dir {
        if let Err(err) = tokio::fs::remove_dir_all(&dir).await {
            if err.kind() != std::io::ErrorKind::NotFound {
                tracing::warn!(error = %err, path = %dir.display(), "failed to clean up run directory");
            }
        }
    }
}

fn map_multipart_error(err: MultipartError) -> ApiError {
    if err.status() == StatusCode::PAYLOAD_TOO_LARGE {
        ApiError::payload_too_large("Request exceeds the 501 MiB limit")
    } else {
        ApiError::invalid_request("Malformed multipart request")
    }
}

async fn create_run(
    State(state): State<Arc<AppState>>,
    request: Request,
) -> Result<Response, ApiError> {
    let worker = state.runtime.worker_status().await;
    if worker.state != WorkerState::Ready {
        return Err(ApiError::worker_unavailable(worker.state.as_str()));
    }
    let multipart = Multipart::from_request(request, &())
        .await
        .map_err(|rejection| {
            if rejection.status() == StatusCode::PAYLOAD_TOO_LARGE {
                ApiError::payload_too_large("Request exceeds the 501 MiB limit")
            } else {
                ApiError::invalid_request("Malformed multipart request")
            }
        })?;
    match create_run_inner(state.clone(), multipart).await {
        Ok((detail, id)) => {
            if let Err(err) = state.runtime.tx.send(ControlMsg::RunQueued) {
                tracing::warn!(error = %err, "failed to notify orchestrator about uploaded run");
            }
            let mut response = json_response(detail);
            *response.status_mut() = StatusCode::CREATED;
            if let Ok(value) = HeaderValue::from_str(&format!("/api/runs/{id}")) {
                response.headers_mut().insert(LOCATION, value);
            }
            Ok(response)
        }
        Err((error, cleanup)) => {
            cleanup_dir(cleanup).await;
            Err(error)
        }
    }
}

async fn create_run_inner(
    state: Arc<AppState>,
    mut multipart: Multipart,
) -> Result<(RunDetail, String), (ApiError, Option<PathBuf>)> {
    let mut had_other_field = false;
    let mut saved: Option<SavedUpload> = None;
    let mut run_dir_for_cleanup: Option<PathBuf> = None;

    loop {
        let next = multipart
            .next_field()
            .await
            .map_err(|err| (map_multipart_error(err), run_dir_for_cleanup.clone()))?;
        let Some(mut field) = next else {
            break;
        };
        let name = field.name().map(str::to_string);
        if name.as_deref() != Some("video") {
            had_other_field = true;
            while let Some(_chunk) = field
                .chunk()
                .await
                .map_err(|err| (map_multipart_error(err), run_dir_for_cleanup.clone()))?
            {
            }
            continue;
        }
        if saved.is_some() || run_dir_for_cleanup.is_some() {
            return Err((
                ApiError::invalid_request("Multiple video parts are not allowed"),
                run_dir_for_cleanup,
            ));
        }
        let Some(raw_filename) = field.file_name().map(str::to_string) else {
            return Err((
                ApiError::invalid_request("Video part is missing a filename"),
                None,
            ));
        };
        let filename = basename(&raw_filename).to_string();
        validate_filename(&filename).map_err(|msg| (ApiError::invalid_request(msg), None))?;
        let Some(ext) = input_extension(&filename) else {
            return Err((ApiError::unsupported_media_type(), None));
        };
        let stem = video_stem(&filename);
        let id = uuid::Uuid::new_v4().to_string();
        let run_dir = state.config.run_dir(&id);
        tokio::fs::create_dir_all(&run_dir).await.map_err(|err| {
            (
                ApiError::internal(format!("Failed to create run directory: {err}")),
                None,
            )
        })?;
        run_dir_for_cleanup = Some(run_dir.clone());
        let part_path = run_dir.join(format!("input.{ext}.part"));
        let final_path = run_dir.join(format!("input.{ext}"));
        let mut file = tokio::fs::File::create(&part_path).await.map_err(|err| {
            (
                ApiError::internal(format!("Failed to create upload file: {err}")),
                run_dir_for_cleanup.clone(),
            )
        })?;
        let mut hasher = Sha256::new();
        let mut total: u64 = 0;
        loop {
            let chunk = field
                .chunk()
                .await
                .map_err(|err| (map_multipart_error(err), run_dir_for_cleanup.clone()))?;
            let Some(chunk) = chunk else {
                break;
            };
            total += chunk.len() as u64;
            if total > state.config.max_file_bytes {
                drop(file);
                return Err((
                    ApiError::payload_too_large("Video exceeds the 500 MiB limit"),
                    run_dir_for_cleanup,
                ));
            }
            hasher.update(&chunk);
            file.write_all(&chunk).await.map_err(|err| {
                (
                    ApiError::internal(format!("Failed to write upload file: {err}")),
                    run_dir_for_cleanup.clone(),
                )
            })?;
        }
        if total == 0 {
            drop(file);
            return Err((ApiError::empty_video(), run_dir_for_cleanup));
        }
        file.flush().await.map_err(|err| {
            (
                ApiError::internal(format!("Failed to flush upload file: {err}")),
                run_dir_for_cleanup.clone(),
            )
        })?;
        file.sync_all().await.map_err(|err| {
            (
                ApiError::internal(format!("Failed to sync upload file: {err}")),
                run_dir_for_cleanup.clone(),
            )
        })?;
        drop(file);
        tokio::fs::rename(&part_path, &final_path)
            .await
            .map_err(|err| {
                (
                    ApiError::internal(format!("Failed to finalize upload file: {err}")),
                    run_dir_for_cleanup.clone(),
                )
            })?;
        let sha256 = hex_string(&hasher.finalize());
        let created_at = now_timestamp();
        saved = Some(SavedUpload {
            id,
            filename,
            video_stem: stem,
            ext,
            sha256,
            size_bytes: total as i64,
            created_at,
            run_dir,
        });
    }

    let Some(upload) = saved else {
        return Err((ApiError::missing_video(), None));
    };
    if had_other_field {
        return Err((
            ApiError::invalid_request("Exactly one multipart part is allowed"),
            Some(upload.run_dir),
        ));
    }

    let params = FixedParams::default();
    let new_run = NewRun {
        id: upload.id.clone(),
        filename: upload.filename.clone(),
        video_stem: upload.video_stem.clone(),
        input_ext: upload.ext.clone(),
        input_sha256: upload.sha256.clone(),
        size_bytes: upload.size_bytes,
        created_at: upload.created_at.clone(),
        params_json: params.canonical_json(),
    };
    if let Err(err) = state.db.insert_run(&new_run).await {
        tracing::error!(error = %err, "failed to insert run row");
        return Err((
            ApiError::internal("Failed to persist run"),
            Some(upload.run_dir),
        ));
    }
    let row = match state.db.get_run_row(&upload.id).await {
        Ok(Some(row)) => row,
        Ok(None) => {
            return Err((
                ApiError::internal("Failed to reload run"),
                Some(upload.run_dir),
            ))
        }
        Err(err) => {
            tracing::error!(error = %err, "failed to reload run");
            let _ = state.db.delete_run(&upload.id).await;
            return Err((
                ApiError::internal("Failed to load run"),
                Some(upload.run_dir),
            ));
        }
    };
    if let Err(err) = write_meta(&upload.run_dir, &row).await {
        tracing::error!(error = %err, "failed to write initial meta.json");
        let _ = state.db.delete_run(&upload.id).await;
        return Err((
            ApiError::internal("Failed to write run metadata"),
            Some(upload.run_dir),
        ));
    }
    let detail = match state.db.get_run_detail(&upload.id).await {
        Ok(Some(detail)) => detail,
        Ok(None) => {
            let _ = state.db.delete_run(&upload.id).await;
            return Err((
                ApiError::internal("Failed to build run detail"),
                Some(upload.run_dir),
            ));
        }
        Err(err) => {
            tracing::error!(error = %err, "failed to build run detail");
            let _ = state.db.delete_run(&upload.id).await;
            return Err((
                ApiError::internal("Failed to load run"),
                Some(upload.run_dir),
            ));
        }
    };
    Ok((detail, upload.id))
}

async fn cancel_run(
    State(state): State<Arc<AppState>>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Response, ApiError> {
    let id = path_id(path)?;
    let (reply_tx, reply_rx) = tokio::sync::oneshot::channel();
    state
        .runtime
        .tx
        .send(ControlMsg::Cancel {
            run_id: id,
            reply: reply_tx,
        })
        .map_err(|_| ApiError::internal("Orchestrator is not available"))?;
    let (status, detail) = reply_rx
        .await
        .map_err(|_| ApiError::internal("Orchestrator did not respond"))??;
    let mut response = json_response(detail);
    *response.status_mut() = status;
    Ok(response)
}

async fn delete_run(
    State(state): State<Arc<AppState>>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Response, ApiError> {
    let id = path_id(path)?;
    if uuid::Uuid::parse_str(&id).is_err() {
        return Err(ApiError::not_found());
    }
    let row = state
        .db
        .get_run_row(&id)
        .await
        .map_err(|err| {
            tracing::error!(error = %err, "failed to load run for deletion");
            ApiError::internal("Failed to load run")
        })?
        .ok_or_else(ApiError::not_found)?;
    if matches!(row.status, RunStatus::Queued | RunStatus::Running) {
        return Err(ApiError::run_active());
    }
    let run_dir = state.config.run_dir(&id);
    match tokio::fs::remove_dir_all(&run_dir).await {
        Ok(()) => {}
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => {}
        Err(err) => {
            tracing::error!(error = %err, path = %run_dir.display(), "failed to delete run directory");
            return Err(ApiError::internal("Failed to delete run directory"));
        }
    }
    state.db.delete_run(&id).await.map_err(|err| {
        tracing::error!(error = %err, "failed to delete run row");
        ApiError::internal("Failed to delete run")
    })?;
    Ok(StatusCode::NO_CONTENT.into_response())
}

enum ArtifactKind {
    Glb,
    Npz,
    Preview,
}

async fn get_glb(
    State(state): State<Arc<AppState>>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Response, ApiError> {
    serve_artifact(state, path, ArtifactKind::Glb).await
}

async fn get_npz(
    State(state): State<Arc<AppState>>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Response, ApiError> {
    serve_artifact(state, path, ArtifactKind::Npz).await
}

async fn get_preview(
    State(state): State<Arc<AppState>>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Response, ApiError> {
    serve_artifact(state, path, ArtifactKind::Preview).await
}

enum VerifyError {
    Missing,
    Mismatch,
}

async fn verify_file(
    path: &FsPath,
    expected_size: i64,
    expected_sha: &str,
) -> Result<(), VerifyError> {
    let metadata = match tokio::fs::metadata(path).await {
        Ok(metadata) => metadata,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return Err(VerifyError::Missing),
        Err(_) => return Err(VerifyError::Mismatch),
    };
    if metadata.len() as i64 != expected_size {
        return Err(VerifyError::Mismatch);
    }
    let mut file = match tokio::fs::File::open(path).await {
        Ok(file) => file,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return Err(VerifyError::Missing),
        Err(_) => return Err(VerifyError::Mismatch),
    };
    let mut hasher = Sha256::new();
    let mut buffer = [0u8; 64 * 1024];
    loop {
        let read = file
            .read(&mut buffer)
            .await
            .map_err(|_| VerifyError::Mismatch)?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read]);
    }
    if hex_string(&hasher.finalize()) != expected_sha {
        return Err(VerifyError::Mismatch);
    }
    Ok(())
}

async fn serve_artifact(
    state: Arc<AppState>,
    path: Result<Path<String>, PathRejection>,
    kind: ArtifactKind,
) -> Result<Response, ApiError> {
    let id = path_id(path)?;
    if uuid::Uuid::parse_str(&id).is_err() {
        return Err(ApiError::not_found());
    }
    let detail = state
        .db
        .get_run_detail(&id)
        .await
        .map_err(|err| {
            tracing::error!(error = %err, "failed to load run for artifact");
            ApiError::internal("Failed to load run")
        })?
        .ok_or_else(ApiError::not_found)?;
    let summary = detail.summary;
    if summary.status != RunStatus::Succeeded {
        return Err(ApiError::artifact_not_ready());
    }
    let run_dir = state.config.run_dir(&id);
    match kind {
        ArtifactKind::Glb | ArtifactKind::Preview => {
            let (Some(size), Some(sha)) = (
                summary.artifacts.glb.size_bytes,
                summary.artifacts.glb.sha256.clone(),
            ) else {
                return Err(ApiError::artifact_missing(
                    "GLB artifact metadata is missing",
                ));
            };
            let file_path = run_dir.join("motion.glb");
            match verify_file(&file_path, size, &sha).await {
                Ok(()) => {}
                Err(VerifyError::Missing) => {
                    return Err(ApiError::artifact_missing("GLB artifact file is missing"))
                }
                Err(VerifyError::Mismatch) => {
                    return Err(ApiError::artifact_missing(
                        "GLB artifact failed size or checksum validation",
                    ))
                }
            }
            let file = tokio::fs::File::open(&file_path)
                .await
                .map_err(|_| ApiError::artifact_missing("GLB artifact file cannot be opened"))?;
            let disposition = match kind {
                ArtifactKind::Preview => "inline".to_string(),
                _ => format!(
                    "attachment; filename=\"{}_flowhmr.glb\"",
                    summary.video_stem
                ),
            };
            Ok(stream_file_response(
                file,
                size,
                "model/gltf-binary",
                disposition,
            ))
        }
        ArtifactKind::Npz => {
            let Some(size) = summary.artifacts.npz.size_bytes else {
                return Err(ApiError::artifact_not_available());
            };
            let Some(sha) = summary.artifacts.npz.sha256.clone() else {
                return Err(ApiError::artifact_not_available());
            };
            let file_path = run_dir.join("motion.npz");
            match verify_file(&file_path, size, &sha).await {
                Ok(()) => {}
                Err(VerifyError::Missing) => return Err(ApiError::artifact_not_available()),
                Err(VerifyError::Mismatch) => {
                    return Err(ApiError::artifact_missing(
                        "NPZ artifact failed size or checksum validation",
                    ))
                }
            }
            let file = tokio::fs::File::open(&file_path)
                .await
                .map_err(|_| ApiError::artifact_not_available())?;
            Ok(stream_file_response(
                file,
                size,
                "application/octet-stream",
                format!(
                    "attachment; filename=\"{}_flowhmr.npz\"",
                    summary.video_stem
                ),
            ))
        }
    }
}

fn stream_file_response(
    file: tokio::fs::File,
    size: i64,
    content_type: &'static str,
    disposition: String,
) -> Response {
    let body = Body::from_stream(ReaderStream::new(file));
    let mut response = Response::new(body);
    *response.status_mut() = StatusCode::OK;
    let headers = response.headers_mut();
    headers.insert(CONTENT_TYPE, HeaderValue::from_static(content_type));
    if let Ok(value) = HeaderValue::from_str(&disposition) {
        headers.insert(CONTENT_DISPOSITION, value);
    }
    if let Ok(value) = HeaderValue::from_str(&size.to_string()) {
        headers.insert(CONTENT_LENGTH, value);
    }
    headers.insert(CACHE_CONTROL, HeaderValue::from_static("no-store"));
    response
}
