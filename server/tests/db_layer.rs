use mocap_server::db::{CancelFinish, Db, FailureFinish, NewRun, StageUpdate, SuccessFinish};
use mocap_server::error::ErrorBody;
use mocap_server::model::{FixedParams, RunStatus, StageName, StageStatus};
use tempfile::tempdir;

fn new_run(id: &str, created_at: &str, filename: &str, stem: &str, ext: &str) -> NewRun {
    NewRun {
        id: id.to_string(),
        filename: filename.to_string(),
        video_stem: stem.to_string(),
        input_ext: ext.to_string(),
        input_sha256: "a".repeat(64),
        size_bytes: 1234,
        created_at: created_at.to_string(),
        params_json: FixedParams::default().canonical_json(),
    }
}

fn uuid4(n: u8) -> String {
    format!("00000000-0000-4000-8000-{n:012}")
}

#[tokio::test]
async fn migrations_apply_schema_and_pragmas() {
    let dir = tempdir().unwrap();
    let db_path = dir.path().join("mocap.db");
    let db = Db::connect_and_migrate(&db_path).await.unwrap();

    let mut conn = db.pool().acquire().await.unwrap();
    let journal: String = sqlx::query_scalar("PRAGMA journal_mode")
        .fetch_one(&mut *conn)
        .await
        .unwrap();
    assert_eq!(journal.to_ascii_lowercase(), "wal");
    let foreign_keys: i64 = sqlx::query_scalar("PRAGMA foreign_keys")
        .fetch_one(&mut *conn)
        .await
        .unwrap();
    assert_eq!(foreign_keys, 1);
    let busy_timeout: i64 = sqlx::query_scalar("PRAGMA busy_timeout")
        .fetch_one(&mut *conn)
        .await
        .unwrap();
    assert_eq!(busy_timeout, 5000);
    let synchronous: i64 = sqlx::query_scalar("PRAGMA synchronous")
        .fetch_one(&mut *conn)
        .await
        .unwrap();
    assert_eq!(synchronous, 1);

    let tables: Vec<String> = sqlx::query_scalar(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('runs','run_stages') ORDER BY name",
    )
    .fetch_all(&mut *conn)
    .await
    .unwrap();
    assert_eq!(tables, vec!["run_stages".to_string(), "runs".to_string()]);

    // 契约约束已生效。
    let err = sqlx::query(
        "INSERT INTO runs (id, filename, video_stem, input_ext, input_sha256, size_bytes, status, created_at, params_json, fps) VALUES ('x','f','f','avi','h',1,'queued','2026-01-01T00:00:00.000Z','{}',30)",
    )
    .execute(&mut *conn)
    .await
    .unwrap_err();
    assert!(err.to_string().contains("CHECK"), "{err}");
}

#[tokio::test]
async fn insert_query_and_list_runs() {
    let dir = tempdir().unwrap();
    let db = Db::connect_and_migrate(&dir.path().join("mocap.db"))
        .await
        .unwrap();
    let id1 = uuid4(1);
    let id2 = uuid4(2);
    db.insert_run(&new_run(
        &id1,
        "2026-12-05T15:35:10.000Z",
        "first.mp4",
        "first",
        "mp4",
    ))
    .await
    .unwrap();
    db.insert_run(&new_run(
        &id2,
        "2026-12-05T15:36:10.000Z",
        "second.mov",
        "second",
        "mov",
    ))
    .await
    .unwrap();

    let detail = db.get_run_detail(&id1).await.unwrap().unwrap();
    assert_eq!(detail.summary.status, RunStatus::Queued);
    assert_eq!(detail.summary.progress, 0);
    assert!(!detail.summary.cancel_requested);
    assert_eq!(detail.summary.stage, None);
    assert_eq!(detail.summary.fps, 30);
    assert!(!detail.summary.artifacts.glb.available);
    assert_eq!(detail.params, FixedParams::default());
    assert_eq!(detail.stages.len(), 5);
    for (index, stage) in detail.stages.iter().enumerate() {
        assert_eq!(stage.name, StageName::ALL[index]);
        assert_eq!(stage.status, StageStatus::Pending);
        assert_eq!(stage.progress, 0);
        assert_eq!(stage.message, "");
        assert_eq!(stage.started_at, None);
        assert_eq!(stage.finished_at, None);
    }

    assert!(db.get_run_detail("missing").await.unwrap().is_none());
    assert!(db.get_run_detail("not-a-uuid").await.unwrap().is_none());

    let list = db.list_runs(50, 0).await.unwrap();
    assert_eq!(list.total, 2);
    assert_eq!(list.limit, 50);
    assert_eq!(list.offset, 0);
    assert_eq!(list.runs[0].id, id2);
    assert_eq!(list.runs[1].id, id1);
    let page = db.list_runs(1, 1).await.unwrap();
    assert_eq!(page.total, 2);
    assert_eq!(page.runs.len(), 1);
    assert_eq!(page.runs[0].id, id1);

    let queued = db.oldest_queued().await.unwrap().unwrap();
    assert_eq!(queued.id, id1);
    assert_eq!(db.count_queued().await.unwrap(), 2);
}

#[tokio::test]
async fn stage_progress_is_monotonic_and_uses_contract_formula() {
    let dir = tempdir().unwrap();
    let db = Db::connect_and_migrate(&dir.path().join("mocap.db"))
        .await
        .unwrap();
    let id = uuid4(1);
    db.insert_run(&new_run(
        &id,
        "2026-12-05T15:35:10.000Z",
        "example.mp4",
        "example",
        "mp4",
    ))
    .await
    .unwrap();
    assert!(db
        .mark_running(&id, "2026-12-05T15:35:11.000Z", Some("pi4"), Some("0.1.0"))
        .await
        .unwrap());

    // detection 完成：进度 floor((100 + 0 + 0 + 0 + 0) / 5) = 20
    db.apply_stage(StageUpdate {
        run_id: id.clone(),
        stage: StageName::Detection,
        status: StageStatus::Completed,
        progress: 100,
        message: "Bbox done".into(),
        now: "2026-12-05T15:35:20.000Z".into(),
    })
    .await
    .unwrap();
    let detail = db.get_run_detail(&id).await.unwrap().unwrap();
    assert_eq!(detail.summary.progress, 20);
    assert_eq!(detail.summary.stage, Some(StageName::Detection));
    assert_eq!(detail.stages[0].status, StageStatus::Completed);
    assert_eq!(detail.stages[0].progress, 100);
    assert_eq!(detail.stages[0].message, "Bbox done");
    assert_eq!(
        detail.stages[0].started_at.as_deref(),
        Some("2026-12-05T15:35:20.000Z")
    );
    assert_eq!(
        detail.stages[0].finished_at.as_deref(),
        Some("2026-12-05T15:35:20.000Z")
    );

    // generation @50 -> floor((100+0+0+50+0)/5) = 30
    db.apply_stage(StageUpdate {
        run_id: id.clone(),
        stage: StageName::Generation,
        status: StageStatus::Running,
        progress: 50,
        message: "ODE sampling done, exporting".into(),
        now: "2026-12-05T15:36:00.000Z".into(),
    })
    .await
    .unwrap();
    // 重复且进度更低的事件不得让进度回退。
    db.apply_stage(StageUpdate {
        run_id: id.clone(),
        stage: StageName::Generation,
        status: StageStatus::Running,
        progress: 10,
        message: "stale".into(),
        now: "2026-12-05T15:36:01.000Z".into(),
    })
    .await
    .unwrap();
    let detail = db.get_run_detail(&id).await.unwrap().unwrap();
    assert_eq!(detail.summary.progress, 30);
    assert_eq!(detail.stages[3].progress, 50);
    assert_eq!(detail.stages[3].message, "stale");
    assert_eq!(detail.stages[3].message, detail.stages[3].message);
}

#[tokio::test]
async fn duplicate_and_late_stage_updates_merge_without_regressing() {
    let dir = tempdir().unwrap();
    let db = Db::connect_and_migrate(&dir.path().join("mocap.db"))
        .await
        .unwrap();
    let id = uuid4(1);
    db.insert_run(&new_run(
        &id,
        "2026-12-05T15:35:10.000Z",
        "example.mp4",
        "example",
        "mp4",
    ))
    .await
    .unwrap();
    assert!(db
        .mark_running(
            &id,
            "2026-12-05T15:35:11.000Z",
            Some("static"),
            Some("0.1.0")
        )
        .await
        .unwrap());
    for (stage, status, progress, message, now) in [
        (
            StageName::Detection,
            StageStatus::Running,
            0,
            "Starting bbox extraction",
            "2026-12-05T15:35:12.000Z",
        ),
        (
            StageName::Detection,
            StageStatus::Completed,
            100,
            "Bbox done",
            "2026-12-05T15:35:19.000Z",
        ),
        (
            StageName::Camera,
            StageStatus::Running,
            0,
            "Preparing camera",
            "2026-12-05T15:35:19.100Z",
        ),
        (
            StageName::Camera,
            StageStatus::Completed,
            100,
            "camera ready",
            "2026-12-05T15:35:22.000Z",
        ),
        (
            StageName::Generation,
            StageStatus::Running,
            50,
            "ODE sampling done, exporting",
            "2026-12-05T15:35:30.000Z",
        ),
    ] {
        db.apply_stage(StageUpdate {
            run_id: id.clone(),
            stage,
            status,
            progress,
            message: message.into(),
            now: now.into(),
        })
        .await
        .unwrap();
    }

    db.apply_stage(StageUpdate {
        run_id: id.clone(),
        stage: StageName::Detection,
        status: StageStatus::Running,
        progress: 40,
        message: "late detection".into(),
        now: "2026-12-05T15:35:31.000Z".into(),
    })
    .await
    .unwrap();
    db.apply_stage(StageUpdate {
        run_id: id.clone(),
        stage: StageName::Camera,
        status: StageStatus::Running,
        progress: 10,
        message: "late camera".into(),
        now: "2026-12-05T15:35:31.100Z".into(),
    })
    .await
    .unwrap();
    db.apply_stage(StageUpdate {
        run_id: id.clone(),
        stage: StageName::Generation,
        status: StageStatus::Running,
        progress: 10,
        message: "stale generation".into(),
        now: "2026-12-05T15:35:31.200Z".into(),
    })
    .await
    .unwrap();

    let detail = db.get_run_detail(&id).await.unwrap().unwrap();
    assert_eq!(detail.summary.stage, Some(StageName::Generation));
    assert_eq!(detail.summary.progress, 50);
    assert_eq!(detail.stages[0].status, StageStatus::Completed);
    assert_eq!(detail.stages[0].progress, 100);
    assert_eq!(detail.stages[0].message, "late detection");
    assert_eq!(detail.stages[1].status, StageStatus::Completed);
    assert_eq!(detail.stages[1].progress, 100);
    assert_eq!(detail.stages[1].message, "late camera");
    assert_eq!(detail.stages[3].status, StageStatus::Running);
    assert_eq!(detail.stages[3].progress, 50);
    assert_eq!(detail.stages[3].message, "stale generation");

    db.apply_stage(StageUpdate {
        run_id: id.clone(),
        stage: StageName::Generation,
        status: StageStatus::Completed,
        progress: 100,
        message: "Generation complete".into(),
        now: "2026-12-05T15:35:40.000Z".into(),
    })
    .await
    .unwrap();
    let detail = db.get_run_detail(&id).await.unwrap().unwrap();
    assert_eq!(detail.summary.stage, Some(StageName::Generation));
    assert_eq!(detail.stages[3].status, StageStatus::Completed);
    assert_eq!(detail.stages[3].progress, 100);
    assert_eq!(detail.stages[3].message, "Generation complete");
}

#[tokio::test]
async fn finalize_failed_marks_contract_failure_stage_in_all_cases() {
    let dir = tempdir().unwrap();
    let db = Db::connect_and_migrate(&dir.path().join("mocap.db"))
        .await
        .unwrap();

    let before_any_stage = uuid4(1);
    db.insert_run(&new_run(
        &before_any_stage,
        "2026-12-05T15:35:10.000Z",
        "before.mp4",
        "before",
        "mp4",
    ))
    .await
    .unwrap();
    assert!(db
        .mark_running(
            &before_any_stage,
            "2026-12-05T15:35:11.000Z",
            Some("static"),
            Some("0.1.0")
        )
        .await
        .unwrap());
    db.finalize_failed(FailureFinish {
        run_id: before_any_stage.clone(),
        finished_at: "2026-12-05T15:35:20.000Z".into(),
        error_code: "worker_crashed".into(),
        error_message: "Worker process exited unexpectedly".into(),
        duration_ms: Some(9000),
        num_frames: None,
    })
    .await
    .unwrap()
    .unwrap();
    let before = db.get_run_detail(&before_any_stage).await.unwrap().unwrap();
    assert_eq!(before.summary.status, RunStatus::Failed);
    assert_eq!(before.summary.stage, Some(StageName::Detection));
    assert_eq!(before.summary.progress, 0);
    assert_eq!(before.stages[0].status, StageStatus::Failed);
    assert_eq!(before.stages[0].progress, 0);
    assert_eq!(
        before.stages[0].started_at.as_deref(),
        Some("2026-12-05T15:35:20.000Z")
    );
    assert_eq!(
        before.stages[0].finished_at.as_deref(),
        Some("2026-12-05T15:35:20.000Z")
    );
    assert!(before.stages[1..]
        .iter()
        .all(|stage| stage.status == StageStatus::Pending));

    let between_stages = uuid4(2);
    db.insert_run(&new_run(
        &between_stages,
        "2026-12-05T15:35:10.000Z",
        "between.mp4",
        "between",
        "mp4",
    ))
    .await
    .unwrap();
    assert!(db
        .mark_running(
            &between_stages,
            "2026-12-05T15:35:11.000Z",
            Some("static"),
            Some("0.1.0")
        )
        .await
        .unwrap());
    for stage in [StageName::Detection, StageName::Camera] {
        db.apply_stage(StageUpdate {
            run_id: between_stages.clone(),
            stage,
            status: StageStatus::Completed,
            progress: 100,
            message: "done".into(),
            now: "2026-12-05T15:35:20.000Z".into(),
        })
        .await
        .unwrap();
    }
    db.finalize_failed(FailureFinish {
        run_id: between_stages.clone(),
        finished_at: "2026-12-05T15:35:30.000Z".into(),
        error_code: "inference_failed".into(),
        error_message: "RuntimeError: failed between stages".into(),
        duration_ms: Some(19000),
        num_frames: None,
    })
    .await
    .unwrap()
    .unwrap();
    let between = db.get_run_detail(&between_stages).await.unwrap().unwrap();
    assert_eq!(between.summary.status, RunStatus::Failed);
    assert_eq!(between.summary.stage, Some(StageName::FeatureExtract));
    assert_eq!(between.summary.progress, 40);
    assert_eq!(between.stages[0].status, StageStatus::Completed);
    assert_eq!(between.stages[1].status, StageStatus::Completed);
    assert_eq!(between.stages[2].status, StageStatus::Failed);
    assert_eq!(between.stages[2].progress, 0);
    assert_eq!(
        between.stages[2].started_at.as_deref(),
        Some("2026-12-05T15:35:30.000Z")
    );
    assert_eq!(
        between.stages[2].finished_at.as_deref(),
        Some("2026-12-05T15:35:30.000Z")
    );
    assert!(between.stages[3..]
        .iter()
        .all(|stage| stage.status == StageStatus::Pending));

    let all_completed = uuid4(3);
    db.insert_run(&new_run(
        &all_completed,
        "2026-12-05T15:35:10.000Z",
        "all.mp4",
        "all",
        "mp4",
    ))
    .await
    .unwrap();
    assert!(db
        .mark_running(
            &all_completed,
            "2026-12-05T15:35:11.000Z",
            Some("static"),
            Some("0.1.0")
        )
        .await
        .unwrap());
    for stage in StageName::ALL {
        db.apply_stage(StageUpdate {
            run_id: all_completed.clone(),
            stage,
            status: StageStatus::Completed,
            progress: 100,
            message: "done".into(),
            now: "2026-12-05T15:36:00.000Z".into(),
        })
        .await
        .unwrap();
    }
    db.finalize_failed(FailureFinish {
        run_id: all_completed.clone(),
        finished_at: "2026-12-05T15:37:00.000Z".into(),
        error_code: "artifact_missing".into(),
        error_message: "motion.glb: file is missing".into(),
        duration_ms: Some(109000),
        num_frames: Some(151),
    })
    .await
    .unwrap()
    .unwrap();
    let all = db.get_run_detail(&all_completed).await.unwrap().unwrap();
    assert_eq!(all.summary.status, RunStatus::Failed);
    assert_eq!(all.summary.stage, Some(StageName::GlbExport));
    assert_eq!(all.summary.progress, 100);
    assert!(all.stages[..4]
        .iter()
        .all(|stage| stage.status == StageStatus::Completed));
    assert_eq!(all.stages[4].status, StageStatus::Failed);
    assert_eq!(all.stages[4].progress, 100);
    assert_eq!(
        all.stages[4].finished_at.as_deref(),
        Some("2026-12-05T15:37:00.000Z")
    );
}

#[tokio::test]
async fn finalize_success_failed_cancel_and_cascade_delete() {
    let dir = tempdir().unwrap();
    let db = Db::connect_and_migrate(&dir.path().join("mocap.db"))
        .await
        .unwrap();
    let id = uuid4(1);
    db.insert_run(&new_run(
        &id,
        "2026-12-05T15:35:10.000Z",
        "example.mp4",
        "example",
        "mp4",
    ))
    .await
    .unwrap();
    assert!(db
        .mark_running(&id, "2026-12-05T15:35:11.000Z", Some("pi4"), Some("0.1.0"))
        .await
        .unwrap());
    for (index, stage) in StageName::ALL.iter().enumerate() {
        db.apply_stage(StageUpdate {
            run_id: id.clone(),
            stage: *stage,
            status: StageStatus::Completed,
            progress: 100,
            message: format!("stage {index}"),
            now: "2026-12-05T15:36:00.000Z".into(),
        })
        .await
        .unwrap();
    }
    let row = db
        .finalize_succeeded(SuccessFinish {
            run_id: id.clone(),
            finished_at: "2026-12-05T15:37:38.235Z".into(),
            num_frames: 151,
            duration_ms: 45231,
            glb_size: 539888,
            glb_sha256: "b".repeat(64),
            npz_size: 1245600,
            npz_sha256: "c".repeat(64),
            worker_version: Some("0.1.0".into()),
        })
        .await
        .unwrap()
        .unwrap();
    assert_eq!(row.status, RunStatus::Succeeded);
    let detail = db.get_run_detail(&id).await.unwrap().unwrap();
    assert_eq!(detail.summary.status, RunStatus::Succeeded);
    assert_eq!(detail.summary.progress, 100);
    assert_eq!(detail.summary.stage, Some(StageName::GlbExport));
    assert_eq!(detail.summary.error, None);
    assert_eq!(
        detail.summary.finished_at.as_deref(),
        Some("2026-12-05T15:37:38.235Z")
    );
    assert_eq!(detail.summary.num_frames, Some(151));
    assert_eq!(detail.summary.duration_ms, Some(45231));
    assert_eq!(detail.summary.artifacts.glb.size_bytes, Some(539888));
    assert_eq!(detail.summary.artifacts.npz.sha256, Some("c".repeat(64)));
    assert!(detail
        .stages
        .iter()
        .all(|s| s.status == StageStatus::Completed && s.progress == 100));
    // 第二次收尾被忽略（不变量：done 最多处理一次）。
    assert!(db
        .finalize_succeeded(SuccessFinish {
            run_id: id.clone(),
            finished_at: "2026-12-05T15:38:00.000Z".into(),
            num_frames: 1,
            duration_ms: 1,
            glb_size: 1,
            glb_sha256: "d".repeat(64),
            npz_size: 1,
            npz_sha256: "d".repeat(64),
            worker_version: Some("0.1.0".into()),
        })
        .await
        .unwrap()
        .is_none());

    // 失败 Run 路径
    let id2 = uuid4(2);
    db.insert_run(&new_run(
        &id2,
        "2026-12-05T15:35:10.000Z",
        "broken.mov",
        "broken",
        "mov",
    ))
    .await
    .unwrap();
    db.mark_running(
        &id2,
        "2026-12-05T15:35:11.000Z",
        Some("simplevo"),
        Some("0.1.0"),
    )
    .await
    .unwrap();
    db.apply_stage(StageUpdate {
        run_id: id2.clone(),
        stage: StageName::Detection,
        status: StageStatus::Completed,
        progress: 100,
        message: "Bbox done".into(),
        now: "2026-12-05T15:35:20.000Z".into(),
    })
    .await
    .unwrap();
    db.apply_stage(StageUpdate {
        run_id: id2.clone(),
        stage: StageName::Camera,
        status: StageStatus::Completed,
        progress: 100,
        message: "camera ready".into(),
        now: "2026-12-05T15:35:22.000Z".into(),
    })
    .await
    .unwrap();
    db.apply_stage(StageUpdate {
        run_id: id2.clone(),
        stage: StageName::FeatureExtract,
        status: StageStatus::Completed,
        progress: 100,
        message: "SAM done".into(),
        now: "2026-12-05T15:35:29.000Z".into(),
    })
    .await
    .unwrap();
    db.apply_stage(StageUpdate {
        run_id: id2.clone(),
        stage: StageName::Generation,
        status: StageStatus::Running,
        progress: 50,
        message: "ODE sampling done, exporting".into(),
        now: "2026-12-05T15:35:30.000Z".into(),
    })
    .await
    .unwrap();
    db.finalize_failed(FailureFinish {
        run_id: id2.clone(),
        finished_at: "2026-12-05T15:35:33.000Z".into(),
        error_code: "inference_failed".into(),
        error_message: "RuntimeError: CUDA out of memory".into(),
        duration_ms: Some(22000),
        num_frames: None,
    })
    .await
    .unwrap()
    .unwrap();
    let failed = db.get_run_detail(&id2).await.unwrap().unwrap();
    assert_eq!(failed.summary.status, RunStatus::Failed);
    assert_eq!(failed.summary.progress, 70);
    assert_eq!(failed.summary.stage, Some(StageName::Generation));
    assert_eq!(
        failed.summary.error,
        Some(ErrorBody {
            code: "inference_failed".into(),
            message: "RuntimeError: CUDA out of memory".into()
        })
    );
    assert_eq!(failed.stages[0].status, StageStatus::Completed);
    assert_eq!(failed.stages[3].status, StageStatus::Failed);
    assert_eq!(failed.stages[3].progress, 50);
    assert_eq!(
        failed.stages[3].finished_at.as_deref(),
        Some("2026-12-05T15:35:33.000Z")
    );
    assert_eq!(failed.stages[4].status, StageStatus::Pending);
    assert!(!failed.summary.artifacts.glb.available);

    // 取消 Run 路径
    let id3 = uuid4(3);
    db.insert_run(&new_run(
        &id3,
        "2026-12-05T15:35:10.000Z",
        "cancel.mp4",
        "cancel",
        "mp4",
    ))
    .await
    .unwrap();
    db.mark_running(
        &id3,
        "2026-12-05T15:35:11.000Z",
        Some("static"),
        Some("0.1.0"),
    )
    .await
    .unwrap();
    db.apply_stage(StageUpdate {
        run_id: id3.clone(),
        stage: StageName::Detection,
        status: StageStatus::Running,
        progress: 10,
        message: "working".into(),
        now: "2026-12-05T15:35:20.000Z".into(),
    })
    .await
    .unwrap();
    db.set_cancel_requested(&id3).await.unwrap();
    db.finalize_cancelled(CancelFinish {
        run_id: id3.clone(),
        finished_at: "2026-12-05T15:35:25.000Z".into(),
        duration_ms: Some(3012),
    })
    .await
    .unwrap()
    .unwrap();
    let cancelled = db.get_run_detail(&id3).await.unwrap().unwrap();
    assert_eq!(cancelled.summary.status, RunStatus::Cancelled);
    assert!(cancelled.summary.cancel_requested);
    assert_eq!(cancelled.summary.error, None);
    assert_eq!(cancelled.summary.progress, 2); // floor(10/5)
    assert_eq!(cancelled.stages[0].status, StageStatus::Cancelled);
    assert_eq!(cancelled.stages[0].progress, 10);
    assert_eq!(
        cancelled.stages[0].finished_at.as_deref(),
        Some("2026-12-05T15:35:25.000Z")
    );
    assert_eq!(cancelled.stages[1].status, StageStatus::Pending);

    // 排队取消
    let id4 = uuid4(4);
    db.insert_run(&new_run(
        &id4,
        "2026-12-05T15:35:10.000Z",
        "queued.mp4",
        "queued",
        "mp4",
    ))
    .await
    .unwrap();
    assert!(db
        .cancel_queued(&id4, "2026-12-05T15:35:12.000Z")
        .await
        .unwrap());
    let queued_cancelled = db.get_run_detail(&id4).await.unwrap().unwrap();
    assert_eq!(queued_cancelled.summary.status, RunStatus::Cancelled);
    assert!(queued_cancelled.summary.cancel_requested);
    assert_eq!(queued_cancelled.summary.progress, 0);
    assert!(queued_cancelled
        .stages
        .iter()
        .all(|s| s.status == StageStatus::Pending));

    // 删除级联清理 Stage
    assert!(db.delete_run(&id4).await.unwrap());
    assert!(!db.delete_run(&id4).await.unwrap());
    let stage_count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM run_stages WHERE run_id = ?")
        .bind(&id4)
        .fetch_one(db.pool())
        .await
        .unwrap();
    assert_eq!(stage_count, 0);
}

#[tokio::test]
async fn recovery_scan_marks_active_runs_failed_and_preserves_stages() {
    let dir = tempdir().unwrap();
    let db = Db::connect_and_migrate(&dir.path().join("mocap.db"))
        .await
        .unwrap();
    let running = uuid4(1);
    let queued = uuid4(2);
    let succeeded = uuid4(3);
    db.insert_run(&new_run(
        &running,
        "2026-12-05T15:35:10.000Z",
        "run.mp4",
        "run",
        "mp4",
    ))
    .await
    .unwrap();
    db.insert_run(&new_run(
        &queued,
        "2026-12-05T15:35:11.000Z",
        "queued.mp4",
        "queued",
        "mp4",
    ))
    .await
    .unwrap();
    db.insert_run(&new_run(
        &succeeded,
        "2026-12-05T15:35:12.000Z",
        "ok.mp4",
        "ok",
        "mp4",
    ))
    .await
    .unwrap();

    db.mark_running(
        &running,
        "2026-12-05T15:35:20.000Z",
        Some("pi4"),
        Some("0.1.0"),
    )
    .await
    .unwrap();
    db.apply_stage(StageUpdate {
        run_id: running.clone(),
        stage: StageName::Detection,
        status: StageStatus::Completed,
        progress: 100,
        message: "Bbox done".into(),
        now: "2026-12-05T15:35:21.000Z".into(),
    })
    .await
    .unwrap();
    db.apply_stage(StageUpdate {
        run_id: running.clone(),
        stage: StageName::Generation,
        status: StageStatus::Running,
        progress: 50,
        message: "ODE sampling done, exporting".into(),
        now: "2026-12-05T15:35:22.000Z".into(),
    })
    .await
    .unwrap();
    db.set_cancel_requested(&running).await.unwrap();

    db.mark_running(
        &succeeded,
        "2026-12-05T15:35:20.000Z",
        Some("pi4"),
        Some("0.1.0"),
    )
    .await
    .unwrap();
    for stage in StageName::ALL {
        db.apply_stage(StageUpdate {
            run_id: succeeded.clone(),
            stage,
            status: StageStatus::Completed,
            progress: 100,
            message: "done".into(),
            now: "2026-12-05T15:35:30.000Z".into(),
        })
        .await
        .unwrap();
    }
    db.finalize_succeeded(SuccessFinish {
        run_id: succeeded.clone(),
        finished_at: "2026-12-05T15:35:31.000Z".into(),
        num_frames: 10,
        duration_ms: 100,
        glb_size: 10,
        glb_sha256: "b".repeat(64),
        npz_size: 10,
        npz_sha256: "c".repeat(64),
        worker_version: Some("0.1.0".into()),
    })
    .await
    .unwrap()
    .unwrap();

    let recovered = db
        .recover_interrupted_runs("2026-12-06T00:00:00.000Z")
        .await
        .unwrap();
    let ids: Vec<&str> = recovered.iter().map(|r| r.id.as_str()).collect();
    assert!(ids.contains(&running.as_str()));
    assert!(ids.contains(&queued.as_str()));
    assert_eq!(recovered.len(), 2);

    let run_detail = db.get_run_detail(&running).await.unwrap().unwrap();
    assert_eq!(run_detail.summary.status, RunStatus::Failed);
    assert_eq!(
        run_detail.summary.error,
        Some(ErrorBody {
            code: "server_restarted".into(),
            message: "Server restarted before this run finished.".into()
        })
    );
    assert_eq!(
        run_detail.summary.finished_at.as_deref(),
        Some("2026-12-06T00:00:00.000Z")
    );
    assert_eq!(run_detail.summary.progress, 30);
    assert_eq!(run_detail.summary.stage, Some(StageName::Generation));
    assert!(!run_detail.summary.cancel_requested);
    assert_eq!(run_detail.stages[0].status, StageStatus::Completed);
    assert_eq!(run_detail.stages[0].progress, 100);
    assert_eq!(run_detail.stages[3].status, StageStatus::Failed);
    assert_eq!(run_detail.stages[3].progress, 50);
    assert_eq!(
        run_detail.stages[3].finished_at.as_deref(),
        Some("2026-12-06T00:00:00.000Z")
    );
    assert_eq!(run_detail.stages[4].status, StageStatus::Pending);

    let queued_detail = db.get_run_detail(&queued).await.unwrap().unwrap();
    assert_eq!(queued_detail.summary.status, RunStatus::Failed);
    assert_eq!(
        queued_detail.summary.error.as_ref().unwrap().code,
        "server_restarted"
    );
    assert_eq!(queued_detail.summary.stage, None);
    assert_eq!(queued_detail.summary.progress, 0);
    assert!(queued_detail
        .stages
        .iter()
        .all(|s| s.status == StageStatus::Pending));

    let ok_detail = db.get_run_detail(&succeeded).await.unwrap().unwrap();
    assert_eq!(ok_detail.summary.status, RunStatus::Succeeded);
    assert_eq!(ok_detail.summary.error, None);
}
