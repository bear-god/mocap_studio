mod common;

use common::{fake_config, set_behavior, upload_form, TestServer};
use serde_json::json;
use std::time::{Duration, Instant};

fn form(filename: &str, bytes: &[u8]) -> reqwest::multipart::Form {
    upload_form("video", Some(filename), bytes)
}

async fn upload_ok(server: &TestServer, filename: &str, bytes: &[u8]) -> serde_json::Value {
    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(form(filename, bytes))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 201);
    resp.json().await.unwrap()
}

#[tokio::test]
async fn failed_done_marks_run_failed_and_keeps_worker_ready() {
    let server = TestServer::start_fake(json!({"mode": "failed"})).await;
    server.wait_health_ready().await;
    let created = upload_ok(&server, "broken.mov", b"bad video").await;
    let id = created["id"].as_str().unwrap();
    let failed = server.wait_run_status(id, "failed").await;
    assert_eq!(failed["progress"], 70);
    assert_eq!(failed["stage"], "generation");
    assert_eq!(
        failed["error"],
        json!({"code": "inference_failed", "message": "RuntimeError: CUDA out of memory"})
    );
    assert_eq!(failed["cancel_requested"], false);
    assert_eq!(failed["num_frames"], serde_json::Value::Null);
    assert!(failed["finished_at"].is_string());
    assert_eq!(
        failed["artifacts"],
        json!({
            "glb": {"available": false, "size_bytes": null, "sha256": null},
            "npz": {"available": false, "size_bytes": null, "sha256": null}
        })
    );
    let stages = failed["stages"].as_array().unwrap();
    assert_eq!(stages[0]["status"], "completed");
    assert_eq!(stages[1]["status"], "completed");
    assert_eq!(stages[2]["status"], "completed");
    assert_eq!(stages[3]["status"], "failed");
    assert_eq!(stages[3]["progress"], 50);
    assert!(stages[3]["started_at"].is_string());
    assert!(stages[3]["finished_at"].is_string());
    assert_eq!(stages[4]["status"], "pending");
    assert_eq!(stages[4]["progress"], 0);

    let meta: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(
            server
                .dir
                .path()
                .join("output/runs")
                .join(id)
                .join("meta.json"),
        )
        .unwrap(),
    )
    .unwrap();
    assert_eq!(meta["status"], "failed");
    assert_eq!(meta["error"]["code"], "inference_failed");
    assert_eq!(meta["result"], serde_json::Value::Null);

    let resp = server
        .client
        .post(server.url(&format!("/api/runs/{id}/cancel")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 409);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "run_not_active");

    let health = server.wait_health_ready().await;
    assert_eq!(health["worker"]["restarts"], 0);
    assert_eq!(health["worker"]["last_error"], serde_json::Value::Null);
    assert_eq!(health["queue"]["queued"], 0);
    assert_eq!(health["queue"]["running"], serde_json::Value::Null);

    let resp = server
        .client
        .delete(server.url(&format!("/api/runs/{id}")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 204);
    assert!(!server.dir.path().join("output/runs").join(id).exists());
    server.shutdown().await;
}

#[tokio::test]
async fn cancel_queued_and_running_semantics_and_delete_conflicts() {
    let server = TestServer::start_fake(json!({"mode": "wait_cancel"})).await;
    server.wait_health_ready().await;
    let run1 = upload_ok(&server, "dance.mp4", b"first video").await;
    let id1 = run1["id"].as_str().unwrap().to_string();
    server.wait_run_status(&id1, "running").await;

    let run2 = upload_ok(&server, "queued.mp4", b"second video").await;
    let id2 = run2["id"].as_str().unwrap().to_string();
    assert_eq!(run2["status"], "queued");
    assert_eq!(run2["stage"], serde_json::Value::Null);

    let health: serde_json::Value = server
        .client
        .get(server.url("/api/health"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(health["queue"]["queued"], 1);
    assert_eq!(health["queue"]["running"], id1);

    for id in [&id1, &id2] {
        let resp = server
            .client
            .delete(server.url(&format!("/api/runs/{id}")))
            .send()
            .await
            .unwrap();
        assert_eq!(resp.status(), 409);
        let body: serde_json::Value = resp.json().await.unwrap();
        assert_eq!(body["code"], "run_active");
    }

    // 取消排队中的 Run：立即生效，不经过 Worker。
    let resp = server
        .client
        .post(server.url(&format!("/api/runs/{id2}/cancel")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 202);
    let cancelled = resp.json::<serde_json::Value>().await.unwrap();
    assert_eq!(cancelled["status"], "cancelled");
    assert_eq!(cancelled["cancel_requested"], true);
    assert!(cancelled["finished_at"].is_string());
    assert_eq!(cancelled["error"], serde_json::Value::Null);
    assert_eq!(cancelled["progress"], 0);
    assert!(cancelled["stages"]
        .as_array()
        .unwrap()
        .iter()
        .all(|s| s["status"] == "pending"));
    let meta2: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(
            server
                .dir
                .path()
                .join("output/runs")
                .join(&id2)
                .join("meta.json"),
        )
        .unwrap(),
    )
    .unwrap();
    assert_eq!(meta2["status"], "cancelled");
    assert_eq!(meta2["error"], serde_json::Value::Null);
    assert_eq!(meta2["result"], serde_json::Value::Null);

    // 已取消 Run 的取消操作是幂等的。
    let resp = server
        .client
        .post(server.url(&format!("/api/runs/{id2}/cancel")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let again: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(again["status"], "cancelled");

    // 运行中的 Run 不受影响。
    let detail1: serde_json::Value = server
        .client
        .get(server.url(&format!("/api/runs/{id1}")))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(detail1["status"], "running");

    // 取消运行中的 Run：返回 202；收到 done 前保持 running 且 cancel_requested=true。
    let resp = server
        .client
        .post(server.url(&format!("/api/runs/{id1}/cancel")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 202);
    let immediate: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(immediate["status"], "running");
    assert_eq!(immediate["cancel_requested"], true);
    assert_eq!(immediate["error"], serde_json::Value::Null);
    assert_eq!(immediate["finished_at"], serde_json::Value::Null);

    let cancelled = server.wait_run_status(&id1, "cancelled").await;
    assert_eq!(cancelled["error"], serde_json::Value::Null);
    assert_eq!(cancelled["cancel_requested"], true);
    assert!(cancelled["finished_at"].is_string());
    assert_eq!(cancelled["stages"][0]["status"], "cancelled");
    assert!(cancelled["stages"][0]["started_at"].is_string());
    assert!(cancelled["stages"][0]["finished_at"].is_string());
    assert_eq!(cancelled["stages"][1]["status"], "pending");
    assert_eq!(cancelled["stage"], "detection");

    let meta1: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(
            server
                .dir
                .path()
                .join("output/runs")
                .join(&id1)
                .join("meta.json"),
        )
        .unwrap(),
    )
    .unwrap();
    assert_eq!(meta1["status"], "cancelled");
    assert_eq!(meta1["error"], serde_json::Value::Null);
    assert_eq!(meta1["result"], serde_json::Value::Null);

    let health = server.wait_health_ready().await;
    assert_eq!(health["worker"]["restarts"], 0);
    assert_eq!(health["queue"]["queued"], 0);
    assert_eq!(health["queue"]["running"], serde_json::Value::Null);

    // 删除两个已取消的 Run。
    for id in [&id1, &id2] {
        let resp = server
            .client
            .delete(server.url(&format!("/api/runs/{id}")))
            .send()
            .await
            .unwrap();
        assert_eq!(resp.status(), 204);
        assert!(!server.dir.path().join("output/runs").join(id).exists());
    }
    server.shutdown().await;
}

#[tokio::test]
async fn cancel_timeout_kills_worker_and_marks_run_cancelled() {
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "ignore_cancel"});
        let mut config = fake_config(root, &behavior);
        config.timeouts.cancel = Duration::from_millis(350);
        config
    })
    .await;
    server.wait_health_ready().await;
    let created = upload_ok(&server, "stubborn.mp4", b"video data").await;
    let id = created["id"].as_str().unwrap().to_string();
    server.wait_run_status(&id, "running").await;

    let resp = server
        .client
        .post(server.url(&format!("/api/runs/{id}/cancel")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 202);

    let cancelled = server.wait_run_status(&id, "cancelled").await;
    assert_eq!(cancelled["error"], serde_json::Value::Null);
    assert_eq!(cancelled["cancel_requested"], true);
    assert_eq!(cancelled["stages"][0]["status"], "cancelled");
    assert!(cancelled["finished_at"].is_string());

    server
        .wait_health(|h| {
            h["worker"]["state"] == "ready" && h["worker"]["restarts"].as_u64().unwrap() >= 1
        })
        .await;
    let log = std::fs::read_to_string(server.dir.path().join("output/shell.log")).unwrap();
    assert!(log.contains("cancel timeout"), "{log}");

    set_behavior(server.dir.path(), &json!({"mode": "success"}));
    let second = upload_ok(&server, "after-timeout.mp4", b"another video").await;
    server
        .wait_run_status(second["id"].as_str().unwrap(), "succeeded")
        .await;
    server.shutdown().await;
}

#[tokio::test]
async fn dispatch_timeout_fails_run_and_restarts_worker() {
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "no_stage"});
        let mut config = fake_config(root, &behavior);
        config.timeouts.dispatch = Duration::from_millis(300);
        config
    })
    .await;
    server.wait_health_ready().await;
    let created = upload_ok(&server, "silent.mp4", b"video data").await;
    let id = created["id"].as_str().unwrap().to_string();
    let failed = server.wait_run_status(&id, "failed").await;
    assert_eq!(failed["error"]["code"], "worker_timeout");
    assert!(failed["error"]["message"]
        .as_str()
        .unwrap()
        .contains("first stage"));
    assert_eq!(failed["stage"], "detection");
    assert_eq!(failed["progress"], 0);
    assert_eq!(failed["cancel_requested"], false);
    let stages = failed["stages"].as_array().unwrap();
    assert_eq!(stages[0]["status"], "failed");
    assert!(stages[0]["started_at"].is_string());
    assert!(stages[0]["finished_at"].is_string());
    assert!(stages[1..].iter().all(|stage| stage["status"] == "pending"));

    server
        .wait_health(|h| {
            h["worker"]["state"] == "ready" && h["worker"]["restarts"].as_u64().unwrap() >= 1
        })
        .await;
    let log = std::fs::read_to_string(server.dir.path().join("output/shell.log")).unwrap();
    assert!(log.contains("dispatch timeout"), "{log}");

    set_behavior(server.dir.path(), &json!({"mode": "success"}));
    let second = upload_ok(&server, "next.mp4", b"video data").await;
    server
        .wait_run_status(second["id"].as_str().unwrap(), "succeeded")
        .await;
    server.shutdown().await;
}

#[tokio::test]
async fn worker_crash_fails_active_run_and_restarts() {
    let server = TestServer::start_fake(json!({"mode": "crash"})).await;
    server.wait_health_ready().await;
    let created = upload_ok(&server, "crash.mp4", b"video data").await;
    let id = created["id"].as_str().unwrap().to_string();
    let failed = server.wait_run_status(&id, "failed").await;
    assert_eq!(failed["error"]["code"], "worker_crashed");
    assert!(
        failed["error"]["message"]
            .as_str()
            .unwrap()
            .contains("exit code 7"),
        "{}",
        failed["error"]
    );
    assert_eq!(failed["stages"][0]["status"], "failed");
    assert!(failed["stages"][0]["started_at"].is_string());
    assert!(failed["stages"][0]["finished_at"].is_string());
    assert_eq!(failed["stages"][1]["status"], "pending");
    assert_eq!(failed["cancel_requested"], false);
    assert!(failed["finished_at"].is_string());

    server
        .wait_health(|h| {
            h["worker"]["state"] == "ready" && h["worker"]["restarts"].as_u64().unwrap() >= 1
        })
        .await;
    set_behavior(server.dir.path(), &json!({"mode": "success"}));
    let second = upload_ok(&server, "recovered.mp4", b"video data").await;
    server
        .wait_run_status(second["id"].as_str().unwrap(), "succeeded")
        .await;
    server.shutdown().await;
}

#[tokio::test]
async fn artifact_validation_failures_fail_run_and_restart_worker() {
    for mode in ["missing_glb", "bad_sha"] {
        let server = TestServer::start_fake(json!({"mode": mode})).await;
        server.wait_health_ready().await;
        let created = upload_ok(&server, "artifact.mp4", b"video data").await;
        let id = created["id"].as_str().unwrap().to_string();
        let failed = server.wait_run_status(&id, "failed").await;
        assert_eq!(failed["error"]["code"], "artifact_missing", "mode={mode}");
        assert!(
            failed["error"]["message"]
                .as_str()
                .unwrap()
                .contains("motion.glb"),
            "mode={mode}: {}",
            failed["error"]
        );
        assert_eq!(failed["artifacts"]["glb"]["available"], false);
        assert_eq!(failed["stages"][4]["status"], "failed", "mode={mode}");
        assert_eq!(failed["stage"], "glb_export");
        let meta: serde_json::Value = serde_json::from_str(
            &std::fs::read_to_string(
                server
                    .dir
                    .path()
                    .join("output/runs")
                    .join(&id)
                    .join("meta.json"),
            )
            .unwrap(),
        )
        .unwrap();
        assert_eq!(meta["status"], "failed");
        assert_eq!(meta["error"]["code"], "artifact_missing");
        assert_eq!(meta["result"], serde_json::Value::Null);

        server
            .wait_health(|h| {
                h["worker"]["state"] == "ready" && h["worker"]["restarts"].as_u64().unwrap() >= 1
            })
            .await;
        server.shutdown().await;
    }
}

#[tokio::test]
async fn bad_stdout_lines_are_logged_and_ignored() {
    let server = TestServer::start_fake(json!({"mode": "bad_line"})).await;
    server.wait_health_ready().await;
    let created = upload_ok(&server, "good.mp4", b"video data").await;
    let id = created["id"].as_str().unwrap().to_string();
    server.wait_run_status(&id, "succeeded").await;
    let health = server.wait_health_ready().await;
    assert_eq!(health["worker"]["restarts"], 0);
    let log = std::fs::read_to_string(server.dir.path().join("output/shell.log")).unwrap();
    assert!(log.contains("this is not-json-line from worker"), "{log}");
    assert!(
        log.contains("discarding non-JSON worker stdout line"),
        "{log}"
    );
    server.shutdown().await;
}

#[tokio::test]
async fn duplicate_and_late_stage_events_merge_without_failing_run() {
    let server = TestServer::start_fake(json!({"mode": "duplicate_stages"})).await;
    server.wait_health_ready().await;
    let created = upload_ok(&server, "duplicate.mp4", b"video data").await;
    let id = created["id"].as_str().unwrap().to_string();
    let succeeded = server.wait_run_status(&id, "succeeded").await;
    assert_eq!(succeeded["error"], serde_json::Value::Null);
    assert_eq!(succeeded["stage"], "glb_export");
    assert_eq!(succeeded["progress"], 100);
    let stages = succeeded["stages"].as_array().unwrap();
    assert!(stages.iter().all(|stage| stage["status"] == "completed"));
    assert!(stages.iter().all(|stage| stage["progress"] == 100));
    assert_eq!(stages[0]["message"], "Late detection event");
    assert_eq!(stages[1]["message"], "Duplicate camera replay");
    let health = server.wait_health_ready().await;
    assert_eq!(health["worker"]["restarts"], 0);
    assert_eq!(health["worker"]["last_error"], serde_json::Value::Null);
    let log = std::fs::read_to_string(server.dir.path().join("output/shell.log")).unwrap();
    assert!(
        log.contains("merging duplicate or late stage event"),
        "{log}"
    );
    server.shutdown().await;
}

#[tokio::test]
async fn out_of_order_stage_fails_run_with_worker_protocol_error() {
    let server = TestServer::start_fake(json!({"mode": "out_of_order"})).await;
    server.wait_health_ready().await;
    let created = upload_ok(&server, "disorder.mp4", b"video data").await;
    let id = created["id"].as_str().unwrap().to_string();
    let failed = server.wait_run_status(&id, "failed").await;
    assert_eq!(failed["error"]["code"], "worker_protocol_error");
    assert_eq!(failed["stage"], "detection");
    let stages = failed["stages"].as_array().unwrap();
    assert_eq!(stages[0]["status"], "failed");
    assert!(stages[1..].iter().all(|stage| stage["status"] == "pending"));
    server
        .wait_health(|h| {
            h["worker"]["state"] == "ready" && h["worker"]["restarts"].as_u64().unwrap() >= 1
        })
        .await;
    server.shutdown().await;
}

#[tokio::test]
async fn ping_timeout_restarts_worker() {
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "ignore_ping"});
        let mut config = fake_config(root, &behavior);
        config.timeouts.ping_interval = Duration::from_millis(100);
        config.timeouts.pong = Duration::from_millis(150);
        config
    })
    .await;
    server
        .wait_health(|h| h["worker"]["restarts"].as_u64().unwrap() >= 1)
        .await;
    let log = std::fs::read_to_string(server.dir.path().join("output/shell.log")).unwrap();
    assert!(log.contains("did not respond to ping"), "{log}");
    server.shutdown().await;
}

#[tokio::test]
async fn shutdown_escalates_sigterm_then_sigkill_for_deaf_worker() {
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "deaf_shutdown"});
        let mut config = fake_config(root, &behavior);
        config.timeouts.shutdown_grace = Duration::from_millis(150);
        config.timeouts.shutdown_term = Duration::from_millis(150);
        config
    })
    .await;
    server.wait_health_ready().await;
    let TestServer { handle, dir, .. } = server;
    let started = Instant::now();
    handle.shutdown().await;
    let elapsed = started.elapsed();
    assert!(
        elapsed < Duration::from_secs(2),
        "shutdown took too long: {elapsed:?}"
    );
    assert!(
        elapsed >= Duration::from_millis(250),
        "shutdown did not wait for escalation: {elapsed:?}"
    );
    let log = std::fs::read_to_string(dir.path().join("output/shell.log")).unwrap();
    assert!(log.contains("sending SIGTERM"), "{log}");
    assert!(log.contains("sending SIGKILL"), "{log}");
}

#[tokio::test]
async fn delete_keeps_db_row_when_directory_removal_fails() {
    let server = TestServer::start_fake(json!({"mode": "success"})).await;
    server.wait_health_ready().await;
    let created = upload_ok(&server, "blocker.mp4", b"video data").await;
    let id = created["id"].as_str().unwrap().to_string();
    server.wait_run_status(&id, "succeeded").await;
    let run_dir = server.dir.path().join("output/runs").join(&id);
    std::fs::remove_dir_all(&run_dir).unwrap();
    std::fs::write(&run_dir, b"not a directory").unwrap();

    let resp = server
        .client
        .delete(server.url(&format!("/api/runs/{id}")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 500);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "internal_error");

    // 先删目录失败，因此必须保留 DB 行。
    let resp = server
        .client
        .get(server.url(&format!("/api/runs/{id}")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);

    std::fs::remove_file(&run_dir).unwrap();
    let resp = server
        .client
        .delete(server.url(&format!("/api/runs/{id}")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 204);
    let resp = server
        .client
        .get(server.url(&format!("/api/runs/{id}")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);
    server.shutdown().await;
}

#[tokio::test]
async fn non_fatal_engine_load_failure_keeps_worker_and_retries_load() {
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "engine_load_failed", "record_load_pid": "load-pids.txt"});
        let mut config = fake_config(root, &behavior);
        config.timeouts.backoff = vec![Duration::from_millis(150)];
        config.timeouts.unavailable_retry = Duration::from_millis(150);
        config
    })
    .await;
    server
        .wait_health(|h| {
            h["worker"]["last_error"]["code"] == "engine_load_failed"
                && h["worker"]["restarts"] == 0
        })
        .await;
    let log_path = server.dir.path().join("output/shell.log");
    let pid_path = server.dir.path().join("load-pids.txt");
    common::wait_until(Duration::from_secs(2), || {
        let pid_path = pid_path.clone();
        async move {
            std::fs::read_to_string(pid_path)
                .map(|text| text.lines().filter(|line| !line.trim().is_empty()).count() >= 2)
                .unwrap_or(false)
        }
    })
    .await;
    let health: serde_json::Value = server
        .client
        .get(server.url("/api/health"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(health["status"], "degraded");
    assert!(health["worker"]["state"] == "starting" || health["worker"]["state"] == "unavailable");
    assert!(health["worker"]["last_error"]["message"]
        .as_str()
        .unwrap()
        .contains("missing weights"));
    assert_eq!(health["worker"]["restarts"], 0);
    let pids: Vec<String> = std::fs::read_to_string(&pid_path)
        .unwrap()
        .lines()
        .filter(|line| !line.trim().is_empty())
        .map(str::to_string)
        .collect();
    assert!(pids.len() >= 2);
    assert!(pids.iter().all(|pid| pid == &pids[0]));
    let log = std::fs::read_to_string(&log_path).unwrap();
    assert!(log.contains("retrying load on same worker"), "{log}");

    set_behavior(server.dir.path(), &json!({"mode": "success"}));
    let ready = server.wait_health_ready().await;
    assert_eq!(ready["worker"]["restarts"], 0);
    assert_eq!(ready["worker"]["last_error"], serde_json::Value::Null);
    let created = upload_ok(&server, "after-load-retry.mp4", b"video data").await;
    server
        .wait_run_status(created["id"].as_str().unwrap(), "succeeded")
        .await;
    server.shutdown().await;
}

#[tokio::test]
async fn unsupported_protocol_version_from_worker_is_rejected() {
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "wrong_protocol_version"});
        let mut config = fake_config(root, &behavior);
        config.timeouts.backoff = vec![Duration::from_millis(150)];
        config.timeouts.unavailable_retry = Duration::from_millis(150);
        config
    })
    .await;
    server
        .wait_health(|h| {
            h["worker"]["last_error"]["code"] == "unsupported_protocol_version"
                && h["worker"]["restarts"].as_u64().unwrap() >= 1
        })
        .await;
    let health: serde_json::Value = server
        .client
        .get(server.url("/api/health"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(health["status"], "degraded");
    assert!(health["worker"]["protocol_version"].is_null());
    server.shutdown().await;
}

#[tokio::test]
async fn ready_timeout_kills_worker_and_retries_with_timeout_error() {
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "success", "ready_delay_ms": 5000});
        let mut config = fake_config(root, &behavior);
        config.timeouts.ready = Duration::from_millis(200);
        config.timeouts.backoff = vec![Duration::from_millis(150)];
        config.timeouts.unavailable_retry = Duration::from_millis(150);
        config.timeouts.shutdown_grace = Duration::from_millis(150);
        config.timeouts.shutdown_term = Duration::from_millis(150);
        config
    })
    .await;
    server
        .wait_health(|h| {
            h["worker"]["last_error"]["code"] == "worker_timeout"
                && h["worker"]["restarts"].as_u64().unwrap() >= 1
        })
        .await;
    let health: serde_json::Value = server
        .client
        .get(server.url("/api/health"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(health["status"], "degraded");
    assert!(health["worker"]["last_error"]["message"]
        .as_str()
        .unwrap()
        .contains("become ready"));
    let log = std::fs::read_to_string(server.dir.path().join("output/shell.log")).unwrap();
    assert!(log.contains("worker ready timeout"), "{log}");
    server.shutdown().await;
}
