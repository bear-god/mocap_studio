use mocap_server::config::{MAX_FILE_BYTES, MAX_REQUEST_BODY_BYTES};
use mocap_server::model::{
    basename, input_extension, now_timestamp, validate_filename, video_stem, FixedParams,
};
use mocap_server::protocol::{
    encode_command, parse_worker_event, ArtifactClaim, ArtifactsPayload, Command, DoneStatus,
    EngineInfo, StageEventStatus, WorkerEvent, WorkerEventParseError,
};
use serde_json::Value;
use std::path::PathBuf;

fn fixtures_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .join("docs/spec/fixtures")
}

fn session_lines() -> Vec<Value> {
    let text = std::fs::read_to_string(fixtures_dir().join("worker-session.jsonl")).unwrap();
    text.lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect()
}

#[test]
fn contract_limits_match_fixed_parameters() {
    assert_eq!(MAX_FILE_BYTES, 524_288_000);
    assert_eq!(MAX_REQUEST_BODY_BYTES, 525_336_576);
}

#[test]
fn fixed_params_match_contract() {
    let params = FixedParams::default();
    let value = serde_json::to_value(&params).unwrap();
    assert_eq!(
        value,
        serde_json::json!({
            "seed": 0,
            "cfg_scale": 1.0,
            "steps": 20,
            "max_frames": 900,
            "detector": "yolo26m",
            "camera": "auto",
            "person_selection": "auto"
        })
    );
    let canonical = params.canonical_json();
    assert_eq!(
        canonical,
        r#"{"camera":"auto","cfg_scale":1.0,"detector":"yolo26m","max_frames":900,"person_selection":"auto","seed":0,"steps":20}"#
    );
    assert!(!canonical.contains(' '));
    let roundtrip: FixedParams = serde_json::from_str(&canonical).unwrap();
    assert_eq!(roundtrip, params);
}

#[test]
fn video_stem_rules() {
    assert_eq!(video_stem("example.mp4"), "example");
    assert_eq!(video_stem("我的视频.mov"), "video");
    assert_eq!(video_stem("a b#c.mp4"), "a_b_c");
    assert_eq!(video_stem("__..--.mp4"), "video");
    assert_eq!(video_stem("no_extension"), "no_extension");
    let long = format!("{}.mp4", "a".repeat(120));
    assert_eq!(video_stem(&long).len(), 80);
    assert_eq!(video_stem("UPPER.MOV"), "UPPER");
    assert_eq!(video_stem("example.mp4"), "example");
    assert_eq!(video_stem("x").len(), 1);
}

#[test]
fn filename_and_extension_rules() {
    assert_eq!(basename("C:\\fakepath\\My Video.MP4"), "My Video.MP4");
    assert_eq!(basename("/tmp/dir/clip.mov"), "clip.mov");
    assert_eq!(basename("plain.mp4"), "plain.mp4");
    assert_eq!(input_extension("example.MP4"), Some("mp4".to_string()));
    assert_eq!(input_extension("example.Mov"), Some("mov".to_string()));
    assert_eq!(input_extension("example.avi"), None);
    assert_eq!(input_extension("example"), None);
    assert!(validate_filename("example.mp4").is_ok());
    assert!(validate_filename(&"a".repeat(255)).is_ok());
    assert!(validate_filename(&"a".repeat(256)).is_err());
    assert!(validate_filename("").is_err());
}

#[test]
fn timestamp_format_is_rfc3339_millis_utc() {
    let ts = now_timestamp();
    assert_eq!(ts.len(), 24, "unexpected timestamp {ts}");
    assert!(ts.ends_with('Z'));
    assert_eq!(&ts[10..11], "T");
    assert_eq!(&ts[19..20], ".");
    chrono::DateTime::parse_from_rfc3339(&ts).unwrap();
}

#[test]
fn encode_commands_matches_worker_session_fixture() {
    let lines = session_lines();
    let load = Command::Load {
        protocol_version: 1,
        cmd_id: "cmd-001".into(),
    };
    let line = encode_command(&load).unwrap();
    assert!(line.ends_with('\n'));
    assert_eq!(serde_json::from_str::<Value>(&line).unwrap(), lines[0]);

    let run = Command::Run {
        protocol_version: 1,
        cmd_id: "cmd-002".into(),
        run_id: "3f2b1c9e-8a4d-4f6b-9c0e-1d2a3b4c5d6e".into(),
        video_path: "/repo/output/runs/3f2b1c9e-8a4d-4f6b-9c0e-1d2a3b4c5d6e/input.mp4".into(),
        output_dir: "/repo/output/runs/3f2b1c9e-8a4d-4f6b-9c0e-1d2a3b4c5d6e".into(),
        params: FixedParams::default(),
    };
    let line = encode_command(&run).unwrap();
    assert_eq!(serde_json::from_str::<Value>(&line).unwrap(), lines[2]);
    let encoded_run: Value = serde_json::from_str(&line).unwrap();
    assert_eq!(encoded_run["params"], lines[2]["params"]);
    assert_eq!(encoded_run["type"], "run");

    let ping = Command::Ping {
        protocol_version: 1,
        cmd_id: "cmd-003".into(),
    };
    assert_eq!(
        serde_json::from_str::<Value>(&encode_command(&ping).unwrap()).unwrap(),
        lines[16]
    );

    let shutdown = Command::Shutdown {
        protocol_version: 1,
        cmd_id: "cmd-004".into(),
    };
    assert_eq!(
        serde_json::from_str::<Value>(&encode_command(&shutdown).unwrap()).unwrap(),
        lines[18]
    );

    let cancel = Command::Cancel {
        protocol_version: 1,
        cmd_id: "cmd-009".into(),
        run_id: "3f2b1c9e-8a4d-4f6b-9c0e-1d2a3b4c5d6e".into(),
    };
    let cancel_value: Value = serde_json::from_str(&encode_command(&cancel).unwrap()).unwrap();
    assert_eq!(
        cancel_value,
        serde_json::json!({
            "type": "cancel",
            "protocol_version": 1,
            "cmd_id": "cmd-009",
            "run_id": "3f2b1c9e-8a4d-4f6b-9c0e-1d2a3b4c5d6e"
        })
    );

    let parsed_load: Command = serde_json::from_value(lines[0].clone()).unwrap();
    assert_eq!(parsed_load, load);
    let parsed_run: Command = serde_json::from_value(lines[2].clone()).unwrap();
    assert_eq!(parsed_run, run);
}

#[test]
fn parse_worker_events_from_fixtures() {
    let lines = session_lines();
    let ready = parse_worker_event(&lines[1].to_string()).unwrap();
    match &ready {
        WorkerEvent::Ready {
            protocol_version,
            cmd_id,
            worker_version,
            engine,
            ..
        } => {
            assert_eq!(*protocol_version, 1);
            assert_eq!(cmd_id, "cmd-001");
            assert_eq!(worker_version, "0.1.0");
            assert_eq!(
                engine,
                &EngineInfo {
                    camera_backend: "pi4".into(),
                    detector: "yolo26m".into(),
                    device: "cuda".into()
                }
            );
        }
        other => panic!("unexpected event {other:?}"),
    }

    let mut stage_events = Vec::new();
    for line in &lines[3..15] {
        match parse_worker_event(&line.to_string()).unwrap() {
            WorkerEvent::Stage {
                stage,
                status,
                progress,
                message,
                ..
            } => {
                stage_events.push((stage, status, progress, message));
            }
            other => panic!("expected stage, got {other:?}"),
        }
    }
    assert_eq!(stage_events.len(), 12);
    assert_eq!(stage_events[0].0.as_str(), "detection");
    assert_eq!(stage_events[0].1, StageEventStatus::Running);
    assert_eq!(stage_events[0].2, 0);
    assert_eq!(
        stage_events
            .iter()
            .find(|(s, st, p, _)| s.as_str() == "generation"
                && *st == StageEventStatus::Running
                && *p == 50)
            .unwrap()
            .3,
        "ODE sampling done, exporting"
    );

    let done_line = &lines[15];
    match parse_worker_event(&done_line.to_string()).unwrap() {
        WorkerEvent::Done {
            cmd_id,
            run_id,
            status,
            error,
            num_frames,
            fps,
            duration_ms,
            artifacts,
            ..
        } => {
            assert_eq!(cmd_id, "cmd-002");
            assert_eq!(run_id, "3f2b1c9e-8a4d-4f6b-9c0e-1d2a3b4c5d6e");
            assert_eq!(status, DoneStatus::Succeeded);
            assert!(error.is_none());
            assert_eq!(num_frames, Some(151));
            assert_eq!(fps, Some(30));
            assert_eq!(duration_ms, Some(45231));
            assert_eq!(
                artifacts,
                Some(ArtifactsPayload {
                    glb: ArtifactClaim {
                        file: "motion.glb".into(),
                        size_bytes: 539888,
                        sha256: "866f715e3db4d18cb371a1af69780bb4bdf2944eb9233ea62bdf2edfb16afea9"
                            .into()
                    },
                    npz: ArtifactClaim {
                        file: "motion.npz".into(),
                        size_bytes: 1245600,
                        sha256: "c412f5c71a36619007a82068ddbd58cf383518950be59bb3e852a517a5921ae6"
                            .into()
                    }
                })
            );
        }
        other => panic!("expected done, got {other:?}"),
    }

    match parse_worker_event(&lines[17].to_string()).unwrap() {
        WorkerEvent::Pong { cmd_id, .. } => assert_eq!(cmd_id, "cmd-003"),
        other => panic!("expected pong, got {other:?}"),
    }

    let error_text = std::fs::read_to_string(fixtures_dir().join("worker-error.json")).unwrap();
    match parse_worker_event(&error_text).unwrap() {
        WorkerEvent::Error {
            cmd_id,
            run_id,
            code,
            message,
            fatal,
            ..
        } => {
            assert_eq!(cmd_id.as_deref(), Some("cmd-005"));
            assert!(run_id.is_none());
            assert_eq!(code, "engine_load_failed");
            assert_eq!(
                message,
                "Engine load failed: FileNotFoundError: ckpts/flowhmr_latest/flowhmr_latest.ckpt"
            );
            assert!(!fatal);
        }
        other => panic!("expected error, got {other:?}"),
    }
}

#[test]
fn parse_worker_event_rejects_bad_messages() {
    assert!(matches!(
        parse_worker_event("not json").unwrap_err(),
        WorkerEventParseError::InvalidJson(_)
    ));
    assert!(matches!(
        parse_worker_event("{\"type\":\"nope\",\"protocol_version\":1}").unwrap_err(),
        WorkerEventParseError::InvalidMessage(_)
    ));
    assert!(matches!(
        parse_worker_event("{\"type\":\"pong\",\"protocol_version\":2,\"cmd_id\":\"c\"}")
            .unwrap_err(),
        WorkerEventParseError::UnsupportedProtocolVersion(2)
    ));
    let no_version = parse_worker_event("{\"type\":\"pong\",\"cmd_id\":\"c\"}").unwrap_err();
    assert!(matches!(
        no_version,
        WorkerEventParseError::InvalidMessage(_)
    ));
    // 未知字段按向前兼容要求忽略。
    let extra = parse_worker_event(
        "{\"type\":\"pong\",\"protocol_version\":1,\"cmd_id\":\"c\",\"future\":[1,2]}",
    )
    .unwrap();
    assert!(matches!(extra, WorkerEvent::Pong { .. }));
}
