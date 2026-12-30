use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde::{Deserialize, Serialize};

pub const JSON_CONTENT_TYPE: &str = "application/json; charset=utf-8";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ErrorBody {
    pub code: String,
    pub message: String,
}

impl ErrorBody {
    pub fn new(code: impl Into<String>, message: impl Into<String>) -> Self {
        Self {
            code: code.into(),
            message: sanitize_message(&message.into()),
        }
    }
}

#[derive(Debug, Clone)]
pub struct ApiError {
    pub status: StatusCode,
    pub body: ErrorBody,
}

impl ApiError {
    pub fn new(status: StatusCode, code: &'static str, message: impl Into<String>) -> Self {
        Self {
            status,
            body: ErrorBody::new(code, message),
        }
    }

    pub fn invalid_request(message: impl Into<String>) -> Self {
        Self::new(StatusCode::BAD_REQUEST, "invalid_request", message)
    }

    pub fn missing_video() -> Self {
        Self::new(
            StatusCode::BAD_REQUEST,
            "missing_video",
            "Missing video field",
        )
    }

    pub fn empty_video() -> Self {
        Self::new(
            StatusCode::BAD_REQUEST,
            "empty_video",
            "Video file is empty",
        )
    }

    pub fn invalid_query(message: impl Into<String>) -> Self {
        Self::new(StatusCode::BAD_REQUEST, "invalid_query", message)
    }

    pub fn unsupported_media_type() -> Self {
        Self::new(
            StatusCode::UNSUPPORTED_MEDIA_TYPE,
            "unsupported_media_type",
            "Only mp4 and mov videos are supported",
        )
    }

    pub fn payload_too_large(message: impl Into<String>) -> Self {
        Self::new(StatusCode::PAYLOAD_TOO_LARGE, "payload_too_large", message)
    }

    pub fn not_found() -> Self {
        Self::new(StatusCode::NOT_FOUND, "not_found", "Run not found")
    }

    pub fn run_active() -> Self {
        Self::new(
            StatusCode::CONFLICT,
            "run_active",
            "Run is queued or running and cannot be deleted",
        )
    }

    pub fn run_not_active() -> Self {
        Self::new(
            StatusCode::CONFLICT,
            "run_not_active",
            "Run is already finished and cannot be cancelled",
        )
    }

    pub fn artifact_not_ready() -> Self {
        Self::new(
            StatusCode::CONFLICT,
            "artifact_not_ready",
            "Run has not succeeded yet",
        )
    }

    pub fn artifact_not_available() -> Self {
        Self::new(
            StatusCode::NOT_FOUND,
            "artifact_not_available",
            "Artifact is not available",
        )
    }

    pub fn artifact_missing(message: impl Into<String>) -> Self {
        Self::new(
            StatusCode::INTERNAL_SERVER_ERROR,
            "artifact_missing",
            message,
        )
    }

    pub fn worker_unavailable(state: &str) -> Self {
        Self::new(
            StatusCode::SERVICE_UNAVAILABLE,
            "worker_unavailable",
            format!("Worker is not ready (state={state})"),
        )
    }

    pub fn internal(message: impl Into<String>) -> Self {
        Self::new(StatusCode::INTERNAL_SERVER_ERROR, "internal_error", message)
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let mut resp = Json(self.body).into_response();
        *resp.status_mut() = self.status;
        resp.headers_mut().insert(
            axum::http::header::CONTENT_TYPE,
            axum::http::HeaderValue::from_static(JSON_CONTENT_TYPE),
        );
        resp
    }
}

/// 将控制字符压成单个空格，并截断到 500 字符。
pub fn sanitize_single_line(message: &str) -> String {
    let mut out = String::with_capacity(message.len().min(500));
    let mut count = 0usize;
    let mut last_space = false;
    for ch in message.chars() {
        let ch = if ch == '\n' || ch == '\r' || ch == '\t' || ch.is_control() {
            ' '
        } else {
            ch
        };
        if ch == ' ' {
            if last_space {
                continue;
            }
            last_space = true;
        } else {
            last_space = false;
        }
        if count >= 500 {
            break;
        }
        out.push(ch);
        count += 1;
    }
    out.trim().to_string()
}

/// 清洗错误消息；错误对象的消息必须非空。
pub fn sanitize_message(message: &str) -> String {
    let trimmed = sanitize_single_line(message);
    if trimmed.is_empty() {
        "Unknown error".to_string()
    } else {
        trimmed
    }
}
