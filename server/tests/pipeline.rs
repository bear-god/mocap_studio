mod common;

use common::{fake_config, set_behavior, upload_form, TestServer};
use serde_json::json;
use sha2::{Digest, Sha256};

fn upload_bytes(filename: &str, bytes: &[u8]) -> reqwest::multipart::Form {
    upload_form("video", Some(filename), bytes)
}

#[tokio::test]
async fn worker_ready_health_and_upload_503_while_starting() {
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "success", "ready_delay_ms": 400});
        fake_config(root, &behavior)
    })
    .await;
    let resp = server
        .client
        .get(server.url("/api/health"))
        .send()
        .await
        .unwrap();
    let health: serde_json::Value = resp.json().await.unwrap();
    if health["worker"]["state"] == "starting" {
        assert_eq!(health["status"], "degraded");
        assert_eq!(
            health["worker"]["protocol_version"],
            serde_json::Value::Null
        );
        assert_eq!(health["worker"]["camera_backend"], serde_json::Value::Null);
        assert_eq!(health["worker"]["detector"], "yolo26m");
        let resp = server
            .client
            .post(server.url("/api/runs"))
            .multipart(upload_bytes("example.mp4", b"video bytes"))
            .send()
            .await
            .unwrap();
        assert_eq!(resp.status(), 503);
        let body: serde_json::Value = resp.json().await.unwrap();
        assert_eq!(body["code"], "worker_unavailable");
    }
    let ready = server.wait_health_ready().await;
    assert_eq!(ready["status"], "ok");
    assert_eq!(ready["worker"]["state"], "ready");
    assert_eq!(ready["worker"]["protocol_version"], 1);
    assert_eq!(ready["worker"]["worker_version"], "0.1.0");
    assert_eq!(ready["worker"]["camera_backend"], "static");
    assert_eq!(ready["worker"]["detector"], "yolo26m");
    assert_eq!(ready["worker"]["device"], "cuda");
    assert_eq!(ready["worker"]["restarts"], 0);
    assert_eq!(ready["worker"]["last_error"], serde_json::Value::Null);

    let log = std::fs::read_to_string(server.dir.path().join("output/shell.log")).unwrap();
    assert!(!log.is_empty());

    server.shutdown().await;
}

#[tokio::test]
async fn upload_validation_errors_clean_up_and_limits_apply() {
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "success"});
        fake_config(root, &behavior)
    })
    .await;
    server.wait_health_ready().await;

    // multipart 解析失败 / Content-Type 错误。
    let resp = server
        .client
        .post(server.url("/api/runs"))
        .header("content-type", "application/json")
        .body("{}")
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 400);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "invalid_request");

    // 缺少 video part。
    let form = reqwest::multipart::Form::new().text("other", "value");
    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(form)
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 400);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "missing_video");

    // video part 缺少 filename。
    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(upload_form("video", None, b"data"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 400);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "invalid_request");

    // 不支持的扩展名。
    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(upload_bytes("example.avi", b"data"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 415);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "unsupported_media_type");

    // 空文件。
    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(upload_bytes("empty.mp4", b""))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 400);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "empty_video");

    // video part 之外还有额外 part。
    let mut form = upload_form("video", Some("example.mp4"), b"data");
    form = form.text("extra", "nope");
    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(form)
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 400);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "invalid_request");

    // 失败上传不留下 Run 目录或 DB 行。
    let list: serde_json::Value = server
        .client
        .get(server.url("/api/runs"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(list["total"], 0);
    let runs_dir = server.dir.path().join("output/runs");
    assert_eq!(std::fs::read_dir(&runs_dir).unwrap().count(), 0);

    // 去除路径并统一扩展名大小写。
    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(upload_form(
            "video",
            Some("Clip Name.MOV"),
            b"movie bytes for basename",
        ))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 201);
    let created: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(created["filename"], "Clip Name.MOV");
    assert_eq!(created["video_stem"], "Clip_Name");
    let id = created["id"].as_str().unwrap().to_string();
    let run_dir = runs_dir.join(&id);
    assert!(run_dir.join("input.mov").is_file());
    assert!(!run_dir.join("input.mov.part").exists());
    assert_eq!(
        std::fs::read(run_dir.join("input.mov")).unwrap(),
        b"movie bytes for basename"
    );
    let mut hasher = Sha256::new();
    hasher.update(b"movie bytes for basename");
    let digest = hasher.finalize();
    let sha: String = digest.iter().map(|b| format!("{b:02x}")).collect();
    let meta: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(run_dir.join("meta.json")).unwrap()).unwrap();
    assert_eq!(meta["input"]["file"], "input.mov");
    assert_eq!(meta["input"]["size_bytes"], 24);
    assert_eq!(meta["input"]["sha256"], sha);
    assert_eq!(meta["status"], "queued");

    server.wait_run_status(&id, "succeeded").await;
    server.shutdown().await;
}

#[tokio::test]
async fn streaming_file_and_request_body_limits_are_enforced() {
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "success"});
        let mut config = fake_config(root, &behavior);
        config.max_file_bytes = 16;
        config.max_request_body_bytes = 4096;
        config
    })
    .await;
    server.wait_health_ready().await;

    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(upload_bytes("big.mp4", &[1u8; 17]))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 413);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "payload_too_large");
    assert_eq!(body["message"], "Video exceeds the 500 MiB limit");
    assert_eq!(
        std::fs::read_dir(server.dir.path().join("output/runs"))
            .unwrap()
            .count(),
        0
    );

    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(upload_bytes("exact.mp4", &[2u8; 16]))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 201);
    let created: serde_json::Value = resp.json().await.unwrap();
    server
        .wait_run_status(created["id"].as_str().unwrap(), "succeeded")
        .await;
    server.shutdown().await;

    // 请求体上限（生产为 501 MiB，这里调小验证）。
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "success"});
        let mut config = fake_config(root, &behavior);
        config.max_request_body_bytes = 300;
        config.max_file_bytes = 1000;
        config
    })
    .await;
    server.wait_health_ready().await;
    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(upload_bytes("too-big.mp4", &vec![3u8; 400]))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 413);
    assert_eq!(
        resp.headers().get("content-type").unwrap(),
        "application/json; charset=utf-8"
    );
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "payload_too_large");
    assert_eq!(
        std::fs::read_dir(server.dir.path().join("output/runs"))
            .unwrap()
            .count(),
        0
    );
    server.shutdown().await;
}

#[tokio::test]
async fn upload_success_pipeline_artifacts_preview_and_delete() {
    let server = TestServer::start_with(|root| {
        let behavior = json!({"mode": "slow_run", "run_delay_ms": 250});
        fake_config(root, &behavior)
    })
    .await;
    server.wait_health_ready().await;

    let video = b"fake mp4 payload bytes";
    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(upload_bytes("example.mp4", video))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 201);
    let location = resp
        .headers()
        .get("location")
        .unwrap()
        .to_str()
        .unwrap()
        .to_string();
    assert_eq!(
        resp.headers().get("content-type").unwrap(),
        "application/json; charset=utf-8"
    );
    let created: serde_json::Value = resp.json().await.unwrap();
    let id = created["id"].as_str().unwrap().to_string();
    assert_eq!(location, format!("/api/runs/{id}"));
    assert_eq!(created["filename"], "example.mp4");
    assert_eq!(created["video_stem"], "example");
    assert_eq!(created["status"], "queued");
    assert_eq!(created["stage"], serde_json::Value::Null);
    assert_eq!(created["progress"], 0);
    assert_eq!(created["cancel_requested"], false);
    assert_eq!(created["error"], serde_json::Value::Null);
    assert_eq!(created["fps"], 30);
    assert_eq!(created["num_frames"], serde_json::Value::Null);
    assert_eq!(created["duration_ms"], serde_json::Value::Null);
    assert_eq!(created["camera_backend"], serde_json::Value::Null);
    assert_eq!(created["created_at"].as_str().unwrap().len(), 24);
    assert_eq!(created["started_at"], serde_json::Value::Null);
    assert_eq!(created["finished_at"], serde_json::Value::Null);
    assert_eq!(
        created["artifacts"],
        json!({
            "glb": {"available": false, "size_bytes": null, "sha256": null},
            "npz": {"available": false, "size_bytes": null, "sha256": null}
        })
    );
    assert_eq!(
        created["params"],
        json!({
            "seed": 0, "cfg_scale": 1.0, "steps": 20, "max_frames": 900,
            "detector": "yolo26m", "camera": "auto", "person_selection": "auto"
        })
    );
    let stages = created["stages"].as_array().unwrap();
    assert_eq!(stages.len(), 5);
    assert_eq!(stages[0]["name"], "detection");
    assert_eq!(stages[4]["name"], "glb_export");
    for stage in stages {
        assert_eq!(stage["status"], "pending");
        assert_eq!(stage["progress"], 0);
        assert_eq!(stage["message"], "");
        assert_eq!(stage["started_at"], serde_json::Value::Null);
        assert_eq!(stage["finished_at"], serde_json::Value::Null);
    }

    let run_dir = server.dir.path().join("output/runs").join(&id);
    assert_eq!(std::fs::read(run_dir.join("input.mp4")).unwrap(), video);
    assert!(!run_dir.join("input.mp4.part").exists());

    // 至少观测一次 running 状态。
    let running = server.wait_run_status(&id, "running").await;
    assert_eq!(running["started_at"].as_str().unwrap().len(), 24);
    assert_eq!(running["camera_backend"], "static");

    // 非成功 Run 的产物端点。
    let resp = server
        .client
        .get(server.url(&format!("/api/runs/{id}/artifact/glb")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 409);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "artifact_not_ready");

    let done = server.wait_run_status(&id, "succeeded").await;
    assert_eq!(done["progress"], 100);
    assert_eq!(done["stage"], "glb_export");
    assert_eq!(done["cancel_requested"], false);
    assert_eq!(done["error"], serde_json::Value::Null);
    assert_eq!(done["num_frames"], 151);
    assert!(done["duration_ms"].as_i64().unwrap() >= 0);
    assert!(done["finished_at"].is_string());
    let stages = done["stages"].as_array().unwrap();
    for stage in stages {
        assert_eq!(stage["status"], "completed");
        assert_eq!(stage["progress"], 100);
        assert!(stage["started_at"].is_string());
        assert!(stage["finished_at"].is_string());
        assert!(!stage["message"].as_str().unwrap().is_empty());
    }
    assert_eq!(
        stages[4]["message"],
        format!(
            "GLB written ({} bytes)",
            std::fs::metadata(run_dir.join("motion.glb")).unwrap().len()
        )
    );
    let glb_bytes = std::fs::read(run_dir.join("motion.glb")).unwrap();
    let npz_bytes = std::fs::read(run_dir.join("motion.npz")).unwrap();
    let glb_sha = hex_sha(&glb_bytes);
    let npz_sha = hex_sha(&npz_bytes);
    assert_eq!(
        done["artifacts"]["glb"],
        json!({"available": true, "size_bytes": glb_bytes.len() as i64, "sha256": glb_sha})
    );
    assert_eq!(
        done["artifacts"]["npz"],
        json!({"available": true, "size_bytes": npz_bytes.len() as i64, "sha256": npz_sha})
    );

    let meta: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(run_dir.join("meta.json")).unwrap()).unwrap();
    assert_eq!(meta["status"], "succeeded");
    assert_eq!(meta["progress"], 100);
    assert_eq!(meta["stage"], "glb_export");
    assert_eq!(meta["error"], serde_json::Value::Null);
    assert_eq!(meta["engine"]["camera_backend"], "static");
    assert_eq!(meta["engine"]["detector"], "yolo26m");
    assert_eq!(meta["engine"]["worker_version"], "0.1.0");
    assert_eq!(meta["result"]["num_frames"], 151);
    assert_eq!(meta["result"]["fps"], 30);
    assert_eq!(
        meta["result"]["artifacts"]["glb"],
        json!({"file": "motion.glb", "size_bytes": glb_bytes.len() as i64, "sha256": glb_sha})
    );
    assert_eq!(
        meta["result"]["artifacts"]["npz"],
        json!({"file": "motion.npz", "size_bytes": npz_bytes.len() as i64, "sha256": npz_sha})
    );

    let resp = server
        .client
        .post(server.url(&format!("/api/runs/{id}/cancel")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 409);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "run_not_active");

    // 列表与详情
    let list: serde_json::Value = server
        .client
        .get(server.url("/api/runs?limit=10&offset=0"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(list["total"], 1);
    assert_eq!(list["limit"], 10);
    assert_eq!(list["offset"], 0);
    assert_eq!(list["runs"][0]["id"], id);
    assert_eq!(list["runs"][0]["status"], "succeeded");
    assert!(list["runs"][0].get("params").is_none());
    assert!(list["runs"][0].get("stages").is_none());
    let detail: serde_json::Value = server
        .client
        .get(server.url(&format!("/api/runs/{id}")))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(detail, done);

    // GLB 附件下载
    let resp = server
        .client
        .get(server.url(&format!("/api/runs/{id}/artifact/glb")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    assert_eq!(
        resp.headers().get("content-type").unwrap(),
        "model/gltf-binary"
    );
    assert_eq!(
        resp.headers().get("content-disposition").unwrap(),
        "attachment; filename=\"example_flowhmr.glb\""
    );
    assert_eq!(resp.headers().get("cache-control").unwrap(), "no-store");
    assert_eq!(
        resp.headers()
            .get("content-length")
            .unwrap()
            .to_str()
            .unwrap(),
        glb_bytes.len().to_string()
    );
    assert_eq!(resp.bytes().await.unwrap().as_ref(), glb_bytes.as_slice());

    // Preview 内联预览
    let resp = server
        .client
        .get(server.url(&format!("/api/runs/{id}/preview")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    assert_eq!(
        resp.headers().get("content-type").unwrap(),
        "model/gltf-binary"
    );
    assert_eq!(resp.headers().get("content-disposition").unwrap(), "inline");
    assert_eq!(resp.headers().get("cache-control").unwrap(), "no-store");
    assert_eq!(resp.bytes().await.unwrap().as_ref(), glb_bytes.as_slice());

    // NPZ 下载
    let resp = server
        .client
        .get(server.url(&format!("/api/runs/{id}/artifact/npz")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    assert_eq!(
        resp.headers().get("content-type").unwrap(),
        "application/octet-stream"
    );
    assert_eq!(
        resp.headers().get("content-disposition").unwrap(),
        "attachment; filename=\"example_flowhmr.npz\""
    );
    assert_eq!(resp.headers().get("cache-control").unwrap(), "no-store");
    assert_eq!(resp.bytes().await.unwrap().as_ref(), npz_bytes.as_slice());

    // 完成后健康检查报告队列状态。
    let health: serde_json::Value = server
        .client
        .get(server.url("/api/health"))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(health["status"], "ok");
    assert_eq!(health["queue"]["queued"], 0);
    assert_eq!(health["queue"]["running"], serde_json::Value::Null);

    // 损坏或缺失产物的处理。
    std::fs::remove_file(run_dir.join("motion.npz")).unwrap();
    let resp = server
        .client
        .get(server.url(&format!("/api/runs/{id}/artifact/npz")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "artifact_not_available");

    std::fs::write(run_dir.join("motion.glb"), b"corrupted").unwrap();
    let resp = server
        .client
        .get(server.url(&format!("/api/runs/{id}/artifact/glb")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 500);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "artifact_missing");
    let resp = server
        .client
        .get(server.url(&format!("/api/runs/{id}/preview")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 500);
    let body: serde_json::Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "artifact_missing");

    // 删除按先目录后 DB 行执行。
    let resp = server
        .client
        .delete(server.url(&format!("/api/runs/{id}")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 204);
    assert_eq!(resp.bytes().await.unwrap().len(), 0);
    assert!(!run_dir.exists());
    let resp = server
        .client
        .get(server.url(&format!("/api/runs/{id}")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);
    let resp = server
        .client
        .delete(server.url(&format!("/api/runs/{id}")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);
    let resp = server
        .client
        .get(server.url(&format!("/api/runs/{id}/artifact/glb")))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);

    // Worker 空闲时响应 ping；再确认新 Run 可正常执行。
    set_behavior(server.dir.path(), &json!({"mode": "success"}));
    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(upload_bytes("second.mov", b"second video"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 201);
    let second: serde_json::Value = resp.json().await.unwrap();
    server
        .wait_run_status(second["id"].as_str().unwrap(), "succeeded")
        .await;

    server.shutdown().await;
}

fn hex_sha(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    hasher
        .finalize()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}
