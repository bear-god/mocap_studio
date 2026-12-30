mod common;

use common::{fake_config, set_behavior, upload_form, TestServer};
use mocap_server::db::Db;
use mocap_server::model::RunStatus;
use mocap_server::server::start_server;
use serde_json::json;
use std::time::Duration;
use tempfile::tempdir;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

fn form(filename: &str, bytes: &[u8]) -> reqwest::multipart::Form {
    upload_form("video", Some(filename), bytes)
}

async fn upload(
    client: &reqwest::Client,
    url: &str,
    filename: &str,
    bytes: &[u8],
) -> serde_json::Value {
    let resp = client
        .post(url)
        .multipart(form(filename, bytes))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 201);
    resp.json().await.unwrap()
}

async fn wait_status(
    client: &reqwest::Client,
    base: &str,
    id: &str,
    expected: &str,
) -> serde_json::Value {
    let start = std::time::Instant::now();
    loop {
        let resp = client
            .get(format!("{base}/api/runs/{id}"))
            .send()
            .await
            .unwrap();
        let value: serde_json::Value = resp.json().await.unwrap();
        if value["status"] == expected {
            return value;
        }
        if start.elapsed() > Duration::from_secs(8) {
            panic!("run {id} did not reach {expected}: {value}");
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

#[tokio::test]
async fn restart_recovery_fails_interrupted_runs_and_preserves_history() {
    let root = tempdir().unwrap();
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(10))
        .no_proxy()
        .build()
        .unwrap();

    // 第一个服务进程：先完成一个 Run，再留下两个中断的 Run。
    let config = fake_config(root.path(), &json!({"mode": "success"}));
    let handle = start_server(config).await.unwrap();
    let base = handle.base_url();
    let start = std::time::Instant::now();
    loop {
        let health: serde_json::Value = client
            .get(format!("{base}/api/health"))
            .send()
            .await
            .unwrap()
            .json()
            .await
            .unwrap();
        if health["worker"]["state"] == "ready" {
            break;
        }
        assert!(start.elapsed() < Duration::from_secs(8));
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let hist = upload(
        &client,
        &format!("{base}/api/runs"),
        "history.mp4",
        b"history video",
    )
    .await;
    let hist_id = hist["id"].as_str().unwrap().to_string();
    wait_status(&client, &base, &hist_id, "succeeded").await;

    set_behavior(root.path(), &json!({"mode": "wait_cancel"}));
    let running = upload(
        &client,
        &format!("{base}/api/runs"),
        "running.mp4",
        b"running video",
    )
    .await;
    let running_id = running["id"].as_str().unwrap().to_string();
    wait_status(&client, &base, &running_id, "running").await;
    tokio::time::timeout(Duration::from_secs(8), async {
        loop {
            let detail: serde_json::Value = client
                .get(format!("{base}/api/runs/{running_id}"))
                .send()
                .await
                .unwrap()
                .json()
                .await
                .unwrap();
            if detail["stages"][0]["status"] == "running" {
                break;
            }
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
    })
    .await
    .unwrap();
    let queued = upload(
        &client,
        &format!("{base}/api/runs"),
        "queued.mov",
        b"queued video",
    )
    .await;
    let queued_id = queued["id"].as_str().unwrap().to_string();
    assert_eq!(queued["status"], "queued");
    let detail: serde_json::Value = client
        .get(format!("{base}/api/runs/{queued_id}"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(detail["status"], "queued");

    // 模拟服务崩溃：不执行优雅关闭，直接丢弃句柄。
    drop(handle);
    tokio::time::sleep(Duration::from_millis(200)).await;

    // 在同一 output 目录与数据库上启动新服务进程。
    set_behavior(root.path(), &json!({"mode": "success"}));
    let config2 = fake_config(root.path(), &json!({"mode": "success"}));
    let handle2 = start_server(config2).await.unwrap();
    let base2 = handle2.base_url();

    let recovered_running: serde_json::Value = client
        .get(format!("{base2}/api/runs/{running_id}"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(recovered_running["status"], "failed");
    assert_eq!(
        recovered_running["error"],
        json!({
            "code": "server_restarted",
            "message": "Server restarted before this run finished."
        })
    );
    assert_eq!(recovered_running["cancel_requested"], false);
    assert!(recovered_running["finished_at"].is_string());
    assert_eq!(recovered_running["stage"], "detection");
    assert_eq!(recovered_running["stages"][0]["status"], "failed");
    assert!(recovered_running["stages"][0]["started_at"].is_string());
    assert!(recovered_running["stages"][0]["finished_at"].is_string());
    assert_eq!(recovered_running["stages"][1]["status"], "pending");
    let meta_running: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(
            root.path()
                .join("output/runs")
                .join(&running_id)
                .join("meta.json"),
        )
        .unwrap(),
    )
    .unwrap();
    assert_eq!(meta_running["status"], "failed");
    assert_eq!(meta_running["error"]["code"], "server_restarted");
    assert_eq!(meta_running["result"], serde_json::Value::Null);

    let recovered_queued: serde_json::Value = client
        .get(format!("{base2}/api/runs/{queued_id}"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(recovered_queued["status"], "failed");
    assert_eq!(recovered_queued["error"]["code"], "server_restarted");
    assert_eq!(recovered_queued["stage"], serde_json::Value::Null);
    assert_eq!(recovered_queued["progress"], 0);
    assert!(recovered_queued["stages"]
        .as_array()
        .unwrap()
        .iter()
        .all(|s| s["status"] == "pending"));
    let meta_queued: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(
            root.path()
                .join("output/runs")
                .join(&queued_id)
                .join("meta.json"),
        )
        .unwrap(),
    )
    .unwrap();
    assert_eq!(meta_queued["status"], "failed");
    assert_eq!(meta_queued["error"]["code"], "server_restarted");
    assert_eq!(meta_queued["result"], serde_json::Value::Null);

    // 历史成功 Run 保持不变。
    let history_detail: serde_json::Value = client
        .get(format!("{base2}/api/runs/{hist_id}"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(history_detail["status"], "succeeded");
    assert_eq!(history_detail["error"], serde_json::Value::Null);
    assert_eq!(history_detail["progress"], 100);
    assert!(history_detail["artifacts"]["glb"]["available"]
        .as_bool()
        .unwrap());
    assert!(root
        .path()
        .join("output/runs")
        .join(&hist_id)
        .join("motion.glb")
        .is_file());
    let meta_hist: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(
            root.path()
                .join("output/runs")
                .join(&hist_id)
                .join("meta.json"),
        )
        .unwrap(),
    )
    .unwrap();
    assert_eq!(meta_hist["status"], "succeeded");
    assert!(meta_hist["result"].is_object());

    // 列表按 created_at DESC 包含全部三个 Run。
    let list: serde_json::Value = client
        .get(format!("{base2}/api/runs"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(list["total"], 3);
    assert_eq!(list["runs"][0]["id"], queued_id);
    assert_eq!(list["runs"][1]["id"], running_id);
    assert_eq!(list["runs"][2]["id"], hist_id);

    // 重启后的 Worker 就绪，可继续处理新 Run。
    let start2 = std::time::Instant::now();
    loop {
        let health: serde_json::Value = client
            .get(format!("{base2}/api/health"))
            .send()
            .await
            .unwrap()
            .json()
            .await
            .unwrap();
        if health["worker"]["state"] == "ready" {
            break;
        }
        assert!(start2.elapsed() < Duration::from_secs(8));
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let new_run = upload(
        &client,
        &format!("{base2}/api/runs"),
        "new.mp4",
        b"new video",
    )
    .await;
    wait_status(
        &client,
        &base2,
        new_run["id"].as_str().unwrap(),
        "succeeded",
    )
    .await;

    handle2.shutdown().await;
}

#[tokio::test]
async fn static_web_dist_is_served_when_present() {
    let server = TestServer::start_with(|root| {
        let dist = root.join("web/dist");
        std::fs::create_dir_all(dist.join("assets")).unwrap();
        std::fs::write(
            dist.join("index.html"),
            "<html><body>mocap app</body></html>",
        )
        .unwrap();
        std::fs::write(dist.join("assets/app.js"), "console.log('app');").unwrap();
        common::config_missing_worker(root)
    })
    .await;

    let resp = server.client.get(server.url("/")).send().await.unwrap();
    assert_eq!(resp.status(), 200);
    assert!(resp.text().await.unwrap().contains("mocap app"));

    let resp = server
        .client
        .get(server.url("/assets/app.js"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    assert_eq!(resp.text().await.unwrap(), "console.log('app');");

    let resp = server
        .client
        .get(server.url("/runs/some-spa-route"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    assert!(resp.text().await.unwrap().contains("mocap app"));

    let resp = server
        .client
        .get(server.url("/api/health"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    assert_eq!(
        resp.headers().get("content-type").unwrap(),
        "application/json; charset=utf-8"
    );
    server.shutdown().await;
}

#[tokio::test]
async fn upload_is_refused_before_reading_body_when_worker_unavailable() {
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "success", "ready_delay_ms": 800});
        fake_config(root, &behavior)
    })
    .await;
    let addr = server.handle.addr;
    let mut stream = tokio::net::TcpStream::connect(addr).await.unwrap();
    let request = format!(
        "POST /api/runs HTTP/1.1\r\nHost: {addr}\r\nContent-Type: multipart/form-data; boundary=----x\r\nContent-Length: 900000000\r\nConnection: close\r\n\r\n"
    );
    stream.write_all(request.as_bytes()).await.unwrap();
    let mut buf = Vec::new();
    let read = tokio::time::timeout(Duration::from_secs(2), async {
        let mut temp = [0u8; 4096];
        loop {
            match stream.read(&mut temp).await {
                Ok(0) => break,
                Ok(n) => {
                    buf.extend_from_slice(&temp[..n]);
                    if buf.windows(4).any(|w| w == b"\r\n\r\n") && buf.contains(&b'}') {
                        break;
                    }
                }
                Err(_) => break,
            }
        }
    })
    .await;
    assert!(
        read.is_ok(),
        "server blocked reading body before checking worker state"
    );
    let text = String::from_utf8_lossy(&buf);
    assert!(
        text.starts_with("HTTP/1.1 503"),
        "unexpected response: {text}"
    );
    assert!(
        text.contains("worker_unavailable"),
        "unexpected response: {text}"
    );
    assert!(
        text.contains("application/json; charset=utf-8"),
        "unexpected response: {text}"
    );
    server.shutdown().await;
}

#[tokio::test]
async fn graceful_shutdown_cancels_active_run_through_worker_done() {
    let root = tempdir().unwrap();
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(10))
        .no_proxy()
        .build()
        .unwrap();
    let config = fake_config(root.path(), &json!({"mode": "wait_cancel"}));
    let handle = start_server(config).await.unwrap();
    let base = handle.base_url();
    let start = std::time::Instant::now();
    loop {
        let health: serde_json::Value = client
            .get(format!("{base}/api/health"))
            .send()
            .await
            .unwrap()
            .json()
            .await
            .unwrap();
        if health["worker"]["state"] == "ready" {
            break;
        }
        assert!(start.elapsed() < Duration::from_secs(8));
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let created = upload(
        &client,
        &format!("{base}/api/runs"),
        "shutdown.mp4",
        b"video data",
    )
    .await;
    let id = created["id"].as_str().unwrap().to_string();
    wait_status(&client, &base, &id, "running").await;
    handle.shutdown().await;

    let db = Db::connect_and_migrate(&root.path().join("output/mocap.db"))
        .await
        .unwrap();
    let detail = db.get_run_detail(&id).await.unwrap().unwrap();
    assert_eq!(detail.summary.status, RunStatus::Cancelled);
    assert_eq!(detail.summary.error, None);
    assert!(detail.summary.finished_at.is_some());
    assert_eq!(
        detail.stages[0].status,
        mocap_server::model::StageStatus::Cancelled
    );
    db.pool().close().await;
    let log = std::fs::read_to_string(root.path().join("output/shell.log")).unwrap();
    assert!(
        log.contains("worker exited during shutdown status=exit code 0"),
        "{log}"
    );
}

#[tokio::test]
async fn worker_spawns_with_repo_root_cwd_and_contract_env() {
    let server = TestServer::start_fake(json!({"mode": "check_env"})).await;
    let health = server.wait_health_ready().await;
    assert_eq!(health["worker"]["restarts"], 0);
    let created = upload(
        &server.client,
        &server.url("/api/runs"),
        "env.mp4",
        b"video data",
    )
    .await;
    wait_status(
        &server.client,
        &server.handle.base_url(),
        created["id"].as_str().unwrap(),
        "succeeded",
    )
    .await;
    server.shutdown().await;
}
