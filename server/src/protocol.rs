use crate::error::ErrorBody;
use crate::model::{FixedParams, StageName};
use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const PROTOCOL_VERSION: u32 = 1;
pub const MAX_PROTOCOL_LINE_BYTES: usize = 1024 * 1024;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type")]
pub enum Command {
    #[serde(rename = "load")]
    Load {
        protocol_version: u32,
        cmd_id: String,
    },
    #[serde(rename = "run")]
    Run {
        protocol_version: u32,
        cmd_id: String,
        run_id: String,
        video_path: String,
        output_dir: String,
        params: FixedParams,
    },
    #[serde(rename = "cancel")]
    Cancel {
        protocol_version: u32,
        cmd_id: String,
        run_id: String,
    },
    #[serde(rename = "ping")]
    Ping {
        protocol_version: u32,
        cmd_id: String,
    },
    #[serde(rename = "shutdown")]
    Shutdown {
        protocol_version: u32,
        cmd_id: String,
    },
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct EngineInfo {
    pub camera_backend: String,
    pub detector: String,
    pub device: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum StageEventStatus {
    Running,
    Completed,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DoneStatus {
    Succeeded,
    Failed,
    Cancelled,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ArtifactClaim {
    pub file: String,
    pub size_bytes: i64,
    pub sha256: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ArtifactsPayload {
    pub glb: ArtifactClaim,
    pub npz: ArtifactClaim,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type")]
pub enum WorkerEvent {
    #[serde(rename = "ready")]
    Ready {
        protocol_version: u32,
        cmd_id: String,
        worker_version: String,
        engine: EngineInfo,
        #[serde(default)]
        timestamp: Option<String>,
    },
    #[serde(rename = "stage")]
    Stage {
        protocol_version: u32,
        run_id: String,
        stage: StageName,
        status: StageEventStatus,
        progress: i64,
        message: String,
        #[serde(default)]
        timestamp: Option<String>,
    },
    #[serde(rename = "done")]
    Done {
        protocol_version: u32,
        cmd_id: String,
        run_id: String,
        status: DoneStatus,
        #[serde(default)]
        error: Option<ErrorBody>,
        #[serde(default)]
        num_frames: Option<i64>,
        #[serde(default)]
        fps: Option<i64>,
        #[serde(default)]
        duration_ms: Option<i64>,
        #[serde(default)]
        artifacts: Option<ArtifactsPayload>,
        #[serde(default)]
        timestamp: Option<String>,
    },
    #[serde(rename = "error")]
    Error {
        protocol_version: u32,
        #[serde(default)]
        cmd_id: Option<String>,
        #[serde(default)]
        run_id: Option<String>,
        code: String,
        message: String,
        fatal: bool,
        #[serde(default)]
        timestamp: Option<String>,
    },
    #[serde(rename = "pong")]
    Pong {
        protocol_version: u32,
        cmd_id: String,
        #[serde(default)]
        timestamp: Option<String>,
    },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum WorkerEventParseError {
    InvalidJson(String),
    InvalidMessage(String),
    UnsupportedProtocolVersion(u32),
}

pub fn encode_command(command: &Command) -> Result<String, serde_json::Error> {
    let mut line = serde_json::to_string(command)?;
    line.push('\n');
    Ok(line)
}

pub fn parse_worker_event(line: &str) -> Result<WorkerEvent, WorkerEventParseError> {
    let value: Value = serde_json::from_str(line)
        .map_err(|err| WorkerEventParseError::InvalidJson(err.to_string()))?;
    let object = value.as_object().ok_or_else(|| {
        WorkerEventParseError::InvalidMessage("message must be a JSON object".into())
    })?;
    let version = object
        .get("protocol_version")
        .ok_or_else(|| WorkerEventParseError::InvalidMessage("missing protocol_version".into()))?;
    let version = version.as_i64().ok_or_else(|| {
        WorkerEventParseError::InvalidMessage("protocol_version must be an integer".into())
    })?;
    if version != i64::from(PROTOCOL_VERSION) {
        let version = u32::try_from(version).unwrap_or(u32::MAX);
        return Err(WorkerEventParseError::UnsupportedProtocolVersion(version));
    }
    let kind = object
        .get("type")
        .and_then(Value::as_str)
        .ok_or_else(|| WorkerEventParseError::InvalidMessage("missing type".into()))?;
    if !matches!(kind, "ready" | "stage" | "done" | "error" | "pong") {
        return Err(WorkerEventParseError::InvalidMessage(format!(
            "unknown event type: {kind}"
        )));
    }
    serde_json::from_value(value)
        .map_err(|err| WorkerEventParseError::InvalidMessage(err.to_string()))
}
