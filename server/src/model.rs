use crate::error::ErrorBody;
use serde::{Deserialize, Serialize};

pub const FPS: i64 = 30;
pub const MAX_FILENAME_CHARS: usize = 255;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FixedParams {
    pub seed: i64,
    pub cfg_scale: f64,
    pub steps: i64,
    pub max_frames: i64,
    pub detector: String,
    pub camera: String,
    pub person_selection: String,
}

impl Default for FixedParams {
    fn default() -> Self {
        Self {
            seed: 0,
            cfg_scale: 1.0,
            steps: 20,
            max_frames: 900,
            detector: "yolo26m".to_string(),
            camera: "auto".to_string(),
            person_selection: "auto".to_string(),
        }
    }
}

impl FixedParams {
    pub fn canonical_json(&self) -> String {
        let value = serde_json::to_value(self).expect("params serialize");
        serde_json::to_string(&value).expect("params serialize")
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum StageName {
    Detection,
    Camera,
    FeatureExtract,
    Generation,
    GlbExport,
}

impl StageName {
    pub const ALL: [StageName; 5] = [
        StageName::Detection,
        StageName::Camera,
        StageName::FeatureExtract,
        StageName::Generation,
        StageName::GlbExport,
    ];

    pub fn as_str(self) -> &'static str {
        match self {
            StageName::Detection => "detection",
            StageName::Camera => "camera",
            StageName::FeatureExtract => "feature_extract",
            StageName::Generation => "generation",
            StageName::GlbExport => "glb_export",
        }
    }

    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "detection" => Some(StageName::Detection),
            "camera" => Some(StageName::Camera),
            "feature_extract" => Some(StageName::FeatureExtract),
            "generation" => Some(StageName::Generation),
            "glb_export" => Some(StageName::GlbExport),
            _ => None,
        }
    }

    pub fn index(self) -> usize {
        match self {
            StageName::Detection => 0,
            StageName::Camera => 1,
            StageName::FeatureExtract => 2,
            StageName::Generation => 3,
            StageName::GlbExport => 4,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RunStatus {
    Queued,
    Running,
    Succeeded,
    Failed,
    Cancelled,
}

impl RunStatus {
    pub fn as_str(self) -> &'static str {
        match self {
            RunStatus::Queued => "queued",
            RunStatus::Running => "running",
            RunStatus::Succeeded => "succeeded",
            RunStatus::Failed => "failed",
            RunStatus::Cancelled => "cancelled",
        }
    }

    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "queued" => Some(RunStatus::Queued),
            "running" => Some(RunStatus::Running),
            "succeeded" => Some(RunStatus::Succeeded),
            "failed" => Some(RunStatus::Failed),
            "cancelled" => Some(RunStatus::Cancelled),
            _ => None,
        }
    }

    pub fn is_terminal(self) -> bool {
        matches!(
            self,
            RunStatus::Succeeded | RunStatus::Failed | RunStatus::Cancelled
        )
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum StageStatus {
    Pending,
    Running,
    Completed,
    Failed,
    Cancelled,
}

impl StageStatus {
    pub fn as_str(self) -> &'static str {
        match self {
            StageStatus::Pending => "pending",
            StageStatus::Running => "running",
            StageStatus::Completed => "completed",
            StageStatus::Failed => "failed",
            StageStatus::Cancelled => "cancelled",
        }
    }

    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "pending" => Some(StageStatus::Pending),
            "running" => Some(StageStatus::Running),
            "completed" => Some(StageStatus::Completed),
            "failed" => Some(StageStatus::Failed),
            "cancelled" => Some(StageStatus::Cancelled),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ArtifactInfo {
    pub available: bool,
    pub size_bytes: Option<i64>,
    pub sha256: Option<String>,
}

impl ArtifactInfo {
    pub fn unavailable() -> Self {
        Self {
            available: false,
            size_bytes: None,
            sha256: None,
        }
    }

    pub fn from_parts(size_bytes: Option<i64>, sha256: Option<String>) -> Self {
        let available = size_bytes.is_some();
        Self {
            available,
            size_bytes,
            sha256,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ArtifactsView {
    pub glb: ArtifactInfo,
    pub npz: ArtifactInfo,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct RunSummary {
    pub id: String,
    pub filename: String,
    pub video_stem: String,
    pub status: RunStatus,
    pub stage: Option<StageName>,
    pub progress: i64,
    pub cancel_requested: bool,
    pub error: Option<ErrorBody>,
    pub created_at: String,
    pub started_at: Option<String>,
    pub finished_at: Option<String>,
    pub num_frames: Option<i64>,
    pub fps: i64,
    pub duration_ms: Option<i64>,
    pub camera_backend: Option<String>,
    pub artifacts: ArtifactsView,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct StageView {
    pub name: StageName,
    pub status: StageStatus,
    pub progress: i64,
    pub message: String,
    pub started_at: Option<String>,
    pub finished_at: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RunDetail {
    #[serde(flatten)]
    pub summary: RunSummary,
    pub params: FixedParams,
    pub stages: Vec<StageView>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RunListResponse {
    pub runs: Vec<RunSummary>,
    pub total: i64,
    pub limit: i64,
    pub offset: i64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct HealthWorker {
    pub state: String,
    pub protocol_version: Option<u32>,
    pub worker_version: Option<String>,
    pub camera_backend: Option<String>,
    pub detector: Option<String>,
    pub device: Option<String>,
    pub restarts: u64,
    pub last_error: Option<ErrorBody>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct HealthQueue {
    pub queued: i64,
    pub running: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct HealthResponse {
    pub status: String,
    pub version: String,
    pub uptime_s: u64,
    pub worker: HealthWorker,
    pub queue: HealthQueue,
}

pub fn basename(filename: &str) -> &str {
    filename.rsplit(['/', '\\']).next().unwrap_or(filename)
}

pub fn validate_filename(filename: &str) -> Result<(), &'static str> {
    if filename.is_empty() {
        return Err("Filename is empty");
    }
    if filename.chars().count() > MAX_FILENAME_CHARS {
        return Err("Filename exceeds 255 characters");
    }
    if filename.chars().any(|c| c.is_control()) {
        return Err("Filename contains control characters");
    }
    Ok(())
}

/// 返回文件名中受支持的小写扩展名（mp4 / mov）。
pub fn input_extension(filename: &str) -> Option<String> {
    let dot = filename.rfind('.')?;
    let ext = filename[dot + 1..].to_ascii_lowercase();
    if ext == "mp4" || ext == "mov" {
        Some(ext)
    } else {
        None
    }
}

pub fn video_stem(filename: &str) -> String {
    let stem = match filename.rfind('.') {
        Some(dot) => &filename[..dot],
        None => filename,
    };
    let mut sanitized = String::new();
    let mut in_run = false;
    for ch in stem.chars() {
        let allowed = ch.is_ascii_alphanumeric() || ch == '.' || ch == '_' || ch == '-';
        if allowed {
            if in_run {
                sanitized.push('_');
                in_run = false;
            }
            sanitized.push(ch);
        } else {
            in_run = true;
        }
    }
    if in_run {
        sanitized.push('_');
    }
    let trimmed = sanitized.trim_matches(['.', '_', '-']);
    let truncated: String = trimmed.chars().take(80).collect();
    if truncated.is_empty() {
        "video".to_string()
    } else {
        truncated
    }
}

pub fn now_timestamp() -> String {
    chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Millis, true)
}

pub fn sha256_hex_bytes(bytes: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    hex_string(&hasher.finalize())
}

pub fn hex_string(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        use std::fmt::Write;
        let _ = write!(out, "{b:02x}");
    }
    out
}
