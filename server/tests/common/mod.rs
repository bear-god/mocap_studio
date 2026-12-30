#![allow(dead_code)]

use mocap_server::config::{Config, Timeouts};
use mocap_server::server::{start_server, ServerHandle};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use tempfile::TempDir;

pub const TEST_PYTHON: &str = "/usr/bin/python3";

pub fn test_timeouts() -> Timeouts {
    Timeouts {
        ready: Duration::from_secs(5),
        ping_interval: Duration::from_secs(15),
        pong: Duration::from_secs(10),
        dispatch: Duration::from_secs(5),
        cancel: Duration::from_secs(3),
        shutdown_grace: Duration::from_secs(2),
        shutdown_term: Duration::from_secs(1),
        backoff: vec![
            Duration::from_millis(100),
            Duration::from_millis(200),
            Duration::from_millis(400),
            Duration::from_millis(800),
            Duration::from_millis(1600),
            Duration::from_millis(3000),
        ],
        unavailable_retry: Duration::from_millis(500),
        request_timeout: Duration::from_secs(60),
    }
}

pub fn config_missing_worker(root: &Path) -> Config {
    let output_dir = root.join("output");
    Config {
        repo_root: root.to_path_buf(),
        output_dir: output_dir.clone(),
        db_path: output_dir.join("mocap.db"),
        bind: "127.0.0.1:0".parse().unwrap(),
        web_dist: root.join("web").join("dist"),
        worker_python: None,
        engine_root: None,
        timeouts: test_timeouts(),
        max_file_bytes: mocap_server::config::MAX_FILE_BYTES,
        max_request_body_bytes: mocap_server::config::MAX_REQUEST_BODY_BYTES,
    }
}

pub fn base_config(root: &Path) -> Config {
    let mut config = config_missing_worker(root);
    config.worker_python = Some(PathBuf::from(TEST_PYTHON));
    config.engine_root = Some(root.join("engine"));
    config
}

pub struct TestServer {
    pub handle: ServerHandle,
    pub dir: TempDir,
    pub client: reqwest::Client,
}

impl TestServer {
    pub async fn start_with(config: impl FnOnce(&Path) -> Config) -> Self {
        let dir = tempfile::tempdir().unwrap();
        let config = config(dir.path());
        let handle = start_server(config).await.unwrap();
        let client = reqwest::Client::builder()
            .timeout(Duration::from_secs(10))
            .no_proxy()
            .build()
            .unwrap();
        Self {
            handle,
            dir,
            client,
        }
    }

    pub async fn start_config_missing() -> Self {
        Self::start_with(config_missing_worker).await
    }

    pub fn url(&self, path: &str) -> String {
        format!("{}{}", self.handle.base_url(), path)
    }

    pub async fn shutdown(self) {
        self.handle.shutdown().await;
    }
}

pub async fn wait_until<F, Fut>(timeout: Duration, mut check: F)
where
    F: FnMut() -> Fut,
    Fut: std::future::Future<Output = bool>,
{
    let start = Instant::now();
    loop {
        if check().await {
            return;
        }
        if start.elapsed() > timeout {
            panic!("condition not met within {timeout:?}");
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

pub fn write_behavior(root: &Path, behavior: &serde_json::Value) {
    std::fs::create_dir_all(root).unwrap();
    std::fs::write(
        root.join("fake_worker.json"),
        serde_json::to_string_pretty(behavior).unwrap(),
    )
    .unwrap();
}

pub fn set_behavior(root: &Path, behavior: &serde_json::Value) {
    write_behavior(root, behavior);
}

pub fn write_fake_worker(root: &Path, behavior: &serde_json::Value) {
    let worker_dir = root.join("worker");
    std::fs::create_dir_all(&worker_dir).unwrap();
    std::fs::write(worker_dir.join("__init__.py"), "").unwrap();
    std::fs::write(
        worker_dir.join("main.py"),
        include_str!("../fixtures/fake_worker.py"),
    )
    .unwrap();
    std::fs::create_dir_all(root.join("engine")).unwrap();
    write_behavior(root, behavior);
}

pub fn fake_config(root: &Path, behavior: &serde_json::Value) -> Config {
    write_fake_worker(root, behavior);
    base_config(root)
}

impl TestServer {
    pub async fn start_fake(behavior: serde_json::Value) -> Self {
        Self::start_with(move |root| fake_config(root, &behavior)).await
    }

    pub async fn wait_health(&self, predicate: impl Fn(&serde_json::Value) -> bool) {
        let timeout = Duration::from_secs(8);
        let start = Instant::now();
        loop {
            let resp = self
                .client
                .get(self.url("/api/health"))
                .send()
                .await
                .unwrap();
            let value: serde_json::Value = resp.json().await.unwrap();
            if predicate(&value) {
                return;
            }
            if start.elapsed() > timeout {
                panic!("health condition not met within {timeout:?}: {value}");
            }
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
    }

    pub async fn wait_health_ready(&self) -> serde_json::Value {
        self.wait_health(|h| h["worker"]["state"] == "ready").await;
        let resp = self
            .client
            .get(self.url("/api/health"))
            .send()
            .await
            .unwrap();
        resp.json().await.unwrap()
    }

    pub async fn wait_run_status(&self, id: &str, expected: &str) -> serde_json::Value {
        let timeout = Duration::from_secs(8);
        let start = Instant::now();
        loop {
            let resp = self
                .client
                .get(self.url(&format!("/api/runs/{id}")))
                .send()
                .await
                .unwrap();
            let value: serde_json::Value = resp.json().await.unwrap();
            if value["status"] == expected {
                return value;
            }
            if start.elapsed() > timeout {
                panic!("run {id} did not reach {expected}: {value}");
            }
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
    }
}

pub fn upload_form(field: &str, filename: Option<&str>, bytes: &[u8]) -> reqwest::multipart::Form {
    let mut part = reqwest::multipart::Part::bytes(bytes.to_vec());
    if let Some(filename) = filename {
        part = part
            .file_name(filename.to_string())
            .mime_str("video/mp4")
            .unwrap();
    }
    reqwest::multipart::Form::new().part(field.to_string(), part)
}
