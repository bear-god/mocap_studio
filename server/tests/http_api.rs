mod common;

use common::TestServer;
use mocap_server::model::RunStatus;
use serde_json::Value;

#[tokio::test]
async fn health_and_basic_api_when_worker_config_missing() {
    let server = TestServer::start_config_missing().await;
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
    let health: Value = resp.json().await.unwrap();
    assert_eq!(health["status"], "degraded");
    assert_eq!(health["version"], "0.1.0");
    assert!(health["uptime_s"].as_u64().is_some());
    assert_eq!(health["worker"]["state"], "unavailable");
    assert_eq!(health["worker"]["protocol_version"], Value::Null);
    assert_eq!(health["worker"]["worker_version"], Value::Null);
    assert_eq!(health["worker"]["camera_backend"], Value::Null);
    assert_eq!(health["worker"]["detector"], "yolo26m");
    assert_eq!(health["worker"]["device"], Value::Null);
    assert_eq!(health["worker"]["restarts"], 0);
    assert_eq!(
        health["worker"]["last_error"]["code"],
        "worker_config_missing"
    );
    assert!(
        health["worker"]["last_error"]["message"]
            .as_str()
            .unwrap()
            .len()
            <= 500
    );
    assert_eq!(health["queue"]["queued"], 0);
    assert_eq!(health["queue"]["running"], Value::Null);

    // 上传在读取请求体之前就以 503 拒绝。
    let form = reqwest::multipart::Form::new().part(
        "video",
        reqwest::multipart::Part::bytes(b"fake video bytes".to_vec())
            .file_name("example.mp4")
            .mime_str("video/mp4")
            .unwrap(),
    );
    let resp = server
        .client
        .post(server.url("/api/runs"))
        .multipart(form)
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 503);
    assert_eq!(
        resp.headers().get("content-type").unwrap(),
        "application/json; charset=utf-8"
    );
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body.as_object().unwrap().len(), 2);
    assert_eq!(body["code"], "worker_unavailable");
    assert_eq!(body["message"], "Worker is not ready (state=unavailable)");

    let resp = server
        .client
        .get(server.url("/api/runs"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    let list: Value = resp.json().await.unwrap();
    assert_eq!(list["runs"], serde_json::json!([]));
    assert_eq!(list["total"], 0);
    assert_eq!(list["limit"], 50);
    assert_eq!(list["offset"], 0);

    for bad in [
        "/api/runs?limit=0",
        "/api/runs?limit=201",
        "/api/runs?limit=abc",
        "/api/runs?limit=-1",
        "/api/runs?offset=-1",
        "/api/runs?offset=x",
        "/api/runs?limit=1.5",
    ] {
        let resp = server.client.get(server.url(bad)).send().await.unwrap();
        assert_eq!(resp.status(), 400, "{bad}");
        let body: Value = resp.json().await.unwrap();
        assert_eq!(body["code"], "invalid_query", "{bad}");
        assert_eq!(body.as_object().unwrap().len(), 2);
    }

    let resp = server
        .client
        .get(server.url("/api/runs/not-a-uuid"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "not_found");

    let resp = server
        .client
        .get(server.url("/api/runs/00000000-0000-4000-8000-000000000001"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "not_found");

    let resp = server
        .client
        .delete(server.url("/api/runs/not-a-uuid"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "not_found");

    let resp = server
        .client
        .post(server.url("/api/runs/not-a-uuid/cancel"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "not_found");

    let resp = server
        .client
        .get(server.url("/api/runs/not-a-uuid/artifact/glb"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "not_found");

    let resp = server
        .client
        .get(server.url("/api/unknown"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 404);
    assert_eq!(
        resp.headers().get("content-type").unwrap(),
        "application/json; charset=utf-8"
    );
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body["code"], "not_found");

    let resp = server
        .client
        .put(server.url("/api/runs"))
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 405);
    let body: Value = resp.json().await.unwrap();
    assert_eq!(body.as_object().unwrap().len(), 2);
    assert!(body["code"].is_string());

    // shell.log 存在；静态前端目录缺失不影响 API。
    assert!(server.dir.path().join("output").join("shell.log").is_file());
    let resp = server.client.get(server.url("/")).send().await.unwrap();
    assert_eq!(resp.status(), 404);

    server.shutdown().await;
    let _ = RunStatus::Queued;
}

#[tokio::test]
async fn cors_allows_only_vite_dev_origins() {
    let server = TestServer::start_config_missing().await;
    let resp = server
        .client
        .get(server.url("/api/health"))
        .header("origin", "http://localhost:5173")
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    assert_eq!(
        resp.headers().get("access-control-allow-origin").unwrap(),
        "http://localhost:5173"
    );

    let resp = server
        .client
        .get(server.url("/api/health"))
        .header("origin", "http://evil.example")
        .send()
        .await
        .unwrap();
    assert_eq!(resp.status(), 200);
    assert!(resp.headers().get("access-control-allow-origin").is_none());

    let resp = server
        .client
        .request(reqwest::Method::OPTIONS, server.url("/api/runs"))
        .header("origin", "http://127.0.0.1:5173")
        .header("access-control-request-method", "POST")
        .header("access-control-request-headers", "content-type")
        .send()
        .await
        .unwrap();
    assert!(
        resp.status().is_success(),
        "preflight status {}",
        resp.status()
    );
    assert_eq!(
        resp.headers().get("access-control-allow-origin").unwrap(),
        "http://127.0.0.1:5173"
    );
    server.shutdown().await;
}
