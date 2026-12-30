use std::env;
use std::fmt;
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::time::Duration;

pub const MAX_FILE_BYTES: u64 = 524_288_000;
pub const MAX_REQUEST_BODY_BYTES: u64 = 525_336_576;
pub const DEFAULT_BIND: &str = "127.0.0.1:8787";

#[derive(Debug, Clone)]
pub struct Timeouts {
    pub ready: Duration,
    pub ping_interval: Duration,
    pub pong: Duration,
    pub dispatch: Duration,
    pub cancel: Duration,
    pub shutdown_grace: Duration,
    pub shutdown_term: Duration,
    pub backoff: Vec<Duration>,
    pub unavailable_retry: Duration,
    pub request_timeout: Duration,
}

impl Default for Timeouts {
    fn default() -> Self {
        Self {
            ready: Duration::from_secs(300),
            ping_interval: Duration::from_secs(15),
            pong: Duration::from_secs(10),
            dispatch: Duration::from_secs(120),
            cancel: Duration::from_secs(30),
            shutdown_grace: Duration::from_secs(10),
            shutdown_term: Duration::from_secs(2),
            backoff: vec![
                Duration::from_secs(1),
                Duration::from_secs(2),
                Duration::from_secs(4),
                Duration::from_secs(8),
                Duration::from_secs(16),
                Duration::from_secs(30),
            ],
            unavailable_retry: Duration::from_secs(60),
            request_timeout: Duration::from_secs(1800),
        }
    }
}

#[derive(Debug, Clone)]
pub struct Config {
    pub repo_root: PathBuf,
    pub output_dir: PathBuf,
    pub db_path: PathBuf,
    pub bind: SocketAddr,
    pub web_dist: PathBuf,
    pub worker_python: Option<PathBuf>,
    pub engine_root: Option<PathBuf>,
    pub timeouts: Timeouts,
    pub max_file_bytes: u64,
    pub max_request_body_bytes: u64,
}

#[derive(Debug)]
pub enum ConfigError {
    InvalidBind(String),
    Env(String),
}

impl fmt::Display for ConfigError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ConfigError::InvalidBind(value) => write!(f, "invalid MOCAP_BIND value: {value}"),
            ConfigError::Env(message) => write!(f, "{message}"),
        }
    }
}

impl std::error::Error for ConfigError {}

impl Config {
    pub fn from_env() -> Result<Self, ConfigError> {
        let repo_root = resolve_repo_root()?;
        let output_dir = match non_empty_env("MOCAP_OUTPUT_DIR") {
            Some(value) => absolutize(Path::new(&value), &repo_root),
            None => repo_root.join("output"),
        };
        let db_path = match non_empty_env("MOCAP_DB_PATH") {
            Some(value) => absolutize(Path::new(&value), &repo_root),
            None => output_dir.join("mocap.db"),
        };
        let bind_raw = non_empty_env("MOCAP_BIND").unwrap_or_else(|| DEFAULT_BIND.to_string());
        let bind: SocketAddr = bind_raw
            .parse()
            .map_err(|_| ConfigError::InvalidBind(bind_raw.clone()))?;
        let web_dist = match non_empty_env("MOCAP_WEB_DIST") {
            Some(value) => absolutize(Path::new(&value), &repo_root),
            None => repo_root.join("web").join("dist"),
        };
        let worker_python = non_empty_env("MOCAP_WORKER_PYTHON").map(|value| {
            let path = PathBuf::from(&value);
            if path.is_absolute() || path.components().count() == 1 {
                path
            } else {
                absolutize(&path, &repo_root)
            }
        });
        let engine_root = non_empty_env("MOCAP_ENGINE_ROOT")
            .map(|value| absolutize(Path::new(&value), &repo_root));
        Ok(Self {
            repo_root,
            output_dir,
            db_path,
            bind,
            web_dist,
            worker_python,
            engine_root,
            timeouts: Timeouts::default(),
            max_file_bytes: MAX_FILE_BYTES,
            max_request_body_bytes: MAX_REQUEST_BODY_BYTES,
        })
    }

    pub fn runs_dir(&self) -> PathBuf {
        self.output_dir.join("runs")
    }

    pub fn run_dir(&self, run_id: &str) -> PathBuf {
        self.runs_dir().join(run_id)
    }

    pub fn worker_config_missing(&self) -> bool {
        self.worker_python.is_none() || self.engine_root.is_none()
    }
}

pub fn resolve_repo_root() -> Result<PathBuf, ConfigError> {
    if let Some(value) = non_empty_env("MOCAP_REPO_ROOT") {
        return Ok(absolutize(
            Path::new(&value),
            &env::current_dir().map_err(env_err)?,
        ));
    }
    if let Ok(exe) = env::current_exe() {
        for ancestor in exe.ancestors() {
            if ancestor.join("server").join("Cargo.toml").is_file()
                || (ancestor.join("worker").join("__init__.py").is_file()
                    && ancestor
                        .join("docs")
                        .join("spec")
                        .join("v1-contracts.md")
                        .is_file())
            {
                return Ok(ancestor.to_path_buf());
            }
        }
    }
    if let Ok(cwd) = env::current_dir() {
        if cwd.join("server").join("Cargo.toml").is_file()
            || (cwd.join("worker").join("__init__.py").is_file()
                && cwd
                    .join("docs")
                    .join("spec")
                    .join("v1-contracts.md")
                    .is_file())
        {
            return Ok(cwd);
        }
    }
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    Ok(manifest.parent().map(Path::to_path_buf).unwrap_or(manifest))
}

fn env_err(err: std::io::Error) -> ConfigError {
    ConfigError::Env(format!("cannot resolve current directory: {err}"))
}

fn non_empty_env(key: &str) -> Option<String> {
    env::var(key).ok().and_then(|value| {
        let trimmed = value.trim();
        if trimmed.is_empty() {
            None
        } else {
            Some(trimmed.to_string())
        }
    })
}

pub fn absolutize(path: &Path, base: &Path) -> PathBuf {
    if path.is_absolute() {
        path.to_path_buf()
    } else {
        base.join(path)
    }
}
