use crate::db::RunRow;
use crate::error::ErrorBody;
use crate::model::{FixedParams, RunStatus, StageName, FPS};
use serde::{Deserialize, Serialize};
use std::path::Path;
use tokio::io::AsyncWriteExt;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct MetaInput {
    pub file: String,
    pub size_bytes: i64,
    pub sha256: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct MetaArtifact {
    pub file: String,
    pub size_bytes: i64,
    pub sha256: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct MetaArtifacts {
    pub glb: MetaArtifact,
    pub npz: MetaArtifact,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct MetaResult {
    pub num_frames: i64,
    pub fps: i64,
    pub duration_ms: i64,
    pub artifacts: MetaArtifacts,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct MetaEngine {
    pub camera_backend: Option<String>,
    pub detector: String,
    pub worker_version: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct MetaSnapshot {
    pub run_id: String,
    pub filename: String,
    pub video_stem: String,
    pub input: MetaInput,
    pub status: RunStatus,
    pub stage: Option<StageName>,
    pub progress: i64,
    pub created_at: String,
    pub started_at: Option<String>,
    pub finished_at: Option<String>,
    pub params: FixedParams,
    pub engine: MetaEngine,
    pub result: Option<MetaResult>,
    pub error: Option<ErrorBody>,
}

impl MetaSnapshot {
    pub fn from_row(row: &RunRow) -> Self {
        let params = row.params();
        let result = if row.status == RunStatus::Succeeded {
            Some(MetaResult {
                num_frames: row.num_frames.unwrap_or(0),
                fps: FPS,
                duration_ms: row.duration_ms.unwrap_or(0),
                artifacts: MetaArtifacts {
                    glb: MetaArtifact {
                        file: "motion.glb".to_string(),
                        size_bytes: row.glb_size.unwrap_or(0),
                        sha256: row.glb_sha256.clone().unwrap_or_default(),
                    },
                    npz: MetaArtifact {
                        file: "motion.npz".to_string(),
                        size_bytes: row.npz_size.unwrap_or(0),
                        sha256: row.npz_sha256.clone().unwrap_or_default(),
                    },
                },
            })
        } else {
            None
        };
        Self {
            run_id: row.id.clone(),
            filename: row.filename.clone(),
            video_stem: row.video_stem.clone(),
            input: MetaInput {
                file: format!("input.{}", row.input_ext),
                size_bytes: row.size_bytes,
                sha256: row.input_sha256.clone(),
            },
            status: row.status,
            stage: row.stage,
            progress: row.progress,
            created_at: row.created_at.clone(),
            started_at: row.started_at.clone(),
            finished_at: row.finished_at.clone(),
            params,
            engine: MetaEngine {
                camera_backend: row.camera_backend.clone(),
                detector: "yolo26m".to_string(),
                worker_version: row.worker_version.clone(),
            },
            result,
            error: if row.status == RunStatus::Failed {
                row.error()
            } else {
                None
            },
        }
    }
}

pub async fn write_meta(run_dir: &Path, row: &RunRow) -> std::io::Result<()> {
    let snapshot = MetaSnapshot::from_row(row);
    let mut text = serde_json::to_string_pretty(&snapshot)
        .map_err(|err| std::io::Error::new(std::io::ErrorKind::InvalidData, err))?;
    text.push('\n');
    write_atomic(run_dir, "meta.json", text.as_bytes()).await
}

pub async fn write_atomic(dir: &Path, filename: &str, bytes: &[u8]) -> std::io::Result<()> {
    let tmp_path = dir.join(format!("{filename}.tmp"));
    let final_path = dir.join(filename);
    let mut file = tokio::fs::File::create(&tmp_path).await?;
    file.write_all(bytes).await?;
    file.flush().await?;
    file.sync_all().await?;
    drop(file);
    tokio::fs::rename(&tmp_path, &final_path).await?;
    Ok(())
}
