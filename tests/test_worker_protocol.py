"""Worker 协议基础单元测试：参数校验、封套字段与 Stage 进度规整。"""

from __future__ import annotations

import json

import pytest

from worker import protocol


def test_fixed_params_match_contract():
    params = protocol.RunParams()
    assert params.to_dict() == {
        "seed": 0,
        "cfg_scale": 1.0,
        "steps": 20,
        "max_frames": 900,
        "detector": "yolo26m",
        "camera": "auto",
        "person_selection": "auto",
    }
    assert protocol.RunParams.from_message(params.to_dict()) == params


@pytest.mark.parametrize("mutate", [
    lambda p: p.pop("seed"),
    lambda p: p.update(extra=1),
    lambda p: p.update(seed=1),
    lambda p: p.update(seed=True),
    lambda p: p.update(cfg_scale=1.5),
    lambda p: p.update(cfg_scale=1),
    lambda p: p.update(steps=19),
    lambda p: p.update(max_frames=901),
    lambda p: p.update(detector="yolox"),
    lambda p: p.update(camera="pi4"),
    lambda p: p.update(person_selection="manual"),
])
def test_params_must_match_exactly(mutate):
    payload = protocol.RunParams().to_dict()
    mutate(payload)
    with pytest.raises(protocol.ParamsError):
        protocol.RunParams.from_message(payload)


def test_timestamps_are_rfc3339_utc_milliseconds():
    stamp = protocol.utc_timestamp()
    assert len(stamp) == len("2026-12-05T15:36:52.120Z")
    assert stamp.endswith("Z")
    assert stamp[10] == "T" and stamp[19] == "."
    # 能按固定格式解析
    from datetime import datetime
    datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%fZ")


def test_sanitize_message_is_single_line_ascii_and_bounded():
    raw = "Found 2 persons\nsecond line\t\x00 " + "x" * 600
    cleaned = protocol.sanitize_message(raw)
    assert "\n" not in cleaned and "\t" not in cleaned and "\x00" not in cleaned
    assert cleaned.startswith("Found 2 persons second line")
    assert len(cleaned) <= 500
    assert cleaned.isascii()
    assert protocol.sanitize_message("中文错误").isascii()
    assert protocol.sanitize_message("") == ""
    assert protocol.sanitize_message("", default="fallback") == "fallback"


def test_parse_json_object_rejects_nan_and_non_objects():
    assert protocol.parse_json_object('{"a": 1}') == {"a": 1}
    assert protocol.parse_json_object('{"a": NaN}') is None
    assert protocol.parse_json_object('{"a": Infinity}') is None
    assert protocol.parse_json_object("[1, 2]") is None
    assert protocol.parse_json_object("{bad") is None
    assert protocol.parse_json_object('{"a": 1} trailing') is None
    assert protocol.parse_json_object('') is None


class Recorder:
    def __init__(self):
        self.events = []

    def __call__(self, stage, status, progress, message):
        self.events.append((stage, status, progress, message))


def test_stage_tracker_enforces_order_monotonicity_and_completion():
    rec = Recorder()
    tracker = protocol.StageTracker(rec)
    tracker.report("detection", 0, "Starting bbox extraction")
    tracker.report("detection", 20, "Detecting with yolo26m")
    tracker.report("detection", 60, "Found 2 person(s)")
    tracker.report("detection", 40, "late lower progress")
    tracker.report("detection", 60, "duplicate")
    tracker.report("camera", 0, "Preparing static camera")
    tracker.report("camera", 100, "static camera ready")
    tracker.report("feature_extract", 60, "SAM: 91/151 frames")
    tracker.report("feature_extract", 100, "SAM done")
    tracker.report("generation", 50, "ODE sampling done, exporting")
    tracker.report("generation", 100, "Generation complete")
    tracker.report("glb_export", 0, "Exporting GLB")
    tracker.report("glb_export", 100, "GLB written (123 bytes)")
    # 完成后的旧阶段与重复事件被忽略
    tracker.report("generation", 100, "again")
    tracker.report("glb_export", 100, "again")

    stages = [event[0] for event in rec.events]
    assert stages == [
        "detection", "detection", "detection", "detection",
        "camera", "camera",
        "feature_extract", "feature_extract", "feature_extract",
        "generation", "generation", "generation",
        "glb_export", "glb_export",
    ]
    for name in protocol.STAGE_NAMES:
        own = [event for event in rec.events if event[0] == name]
        assert own[0][1:] == ("running", 0, own[0][3])
        assert own[-1][1] == "completed" and own[-1][2] == 100
        progress = [event[2] for event in own]
        assert progress == sorted(progress)
    assert [event[3] for event in rec.events if event[0] == "detection" and event[1] == "running"] == [
        "Starting bbox extraction",
        "Detecting with yolo26m",
        "Found 2 person(s)",
    ]


def test_stage_tracker_completes_previous_stage_when_next_starts():
    rec = Recorder()
    tracker = protocol.StageTracker(rec)
    tracker.report("detection", 0, "Starting bbox extraction")
    tracker.report("camera", 0, "Preparing static camera")
    assert rec.events[0:1] == [("detection", "running", 0, "Starting bbox extraction")]
    assert rec.events[1][0:3] == ("detection", "completed", 100)
    assert rec.events[2] == ("camera", "running", 0, "Preparing static camera")


def test_stage_tracker_synthesizes_missing_earlier_stages():
    rec = Recorder()
    tracker = protocol.StageTracker(rec)
    tracker.report("glb_export", 0, "Exporting GLB")
    tracker.report("glb_export", 100, "GLB written (1 bytes)")
    names = [event[0] for event in rec.events]
    for name in protocol.STAGE_NAMES:
        own = [event for event in rec.events if event[0] == name]
        assert own, f"{name} was not emitted"
        assert own[0][1] == "running" and own[0][2] == 0
        assert own[-1][1] == "completed" and own[-1][2] == 100
    # 阶段仍按固定顺序出现
    ordered = [name for i, name in enumerate(names) if i == 0 or names[i - 1] != name]
    assert ordered == list(protocol.STAGE_NAMES)


def test_stage_tracker_clamps_and_emits_first_running_zero():
    rec = Recorder()
    tracker = protocol.StageTracker(rec)
    tracker.report("detection", 100, "Bbox done")
    assert rec.events == [
        ("detection", "running", 0, "Bbox done"),
        ("detection", "completed", 100, "Bbox done"),
    ]


@pytest.mark.parametrize("name, expected", [
    ("detection", "detection"),
    ("camera", "camera"),
    ("feature_extract", "feature_extract"),
    ("generation", "generation"),
    ("glb_export", "glb_export"),
    ("preprocess", None),
    ("sam_extract", None),
    ("unknown", None),
])
def test_map_upstream_stage_hides_internal_stages(name, expected):
    assert protocol.map_upstream_stage(name) == expected

    class EnumLike:
        value = name

    assert protocol.map_upstream_stage(EnumLike()) == expected
    assert protocol.map_upstream_stage(EnumLike()) == expected


def test_message_builders_produce_contract_envelopes():
    error = protocol.error_message("cmd-1", "invalid_message", "bad json", fatal=False)
    assert error["type"] == "error" and error["protocol_version"] == 1
    assert error["cmd_id"] == "cmd-1" and error["run_id"] is None
    assert error["fatal"] is False and error["message"] == "bad json"
    assert error["timestamp"].endswith("Z")

    ready = protocol.ready_message(
        "cmd-2", worker_version="0.1.0", camera_backend="static",
        detector="yolo26m", device="cpu",
    )
    assert ready["type"] == "ready" and ready["cmd_id"] == "cmd-2"
    assert ready["engine"] == {
        "camera_backend": "static", "detector": "yolo26m", "device": "cpu",
    }
    assert ready["worker_version"] == "0.1.0"

    pong = protocol.pong_message("cmd-3")
    assert pong == {
        "type": "pong", "protocol_version": 1, "cmd_id": "cmd-3",
        "timestamp": pong["timestamp"],
    }

    run_id = "3f2b1c9e-8a4d-4f6b-9c0e-1d2a3b4c5d6e"
    stage = protocol.stage_message(run_id, "generation", "running", 50, "half")
    assert stage["type"] == "stage" and stage["stage"] == "generation"
    assert "cmd_id" not in stage
    assert stage["progress"] == 50

    done = protocol.done_message(
        "cmd-4", run_id, "succeeded",
        artifacts={"glb": {"file": "motion.glb", "size_bytes": 10, "sha256": "a" * 64}},
        num_frames=5, duration_ms=12,
    )
    assert done["type"] == "done" and done["status"] == "succeeded"
    assert done["error"] is None and done["fps"] == 30
    assert done["num_frames"] == 5 and done["artifacts"]["glb"]["file"] == "motion.glb"
    # 所有事件都可按协议 JSON 编码且无 NaN
    for message in (error, ready, pong, stage, done):
        encoded = protocol.encode_message(message)
        assert "\n" not in encoded
        json.loads(encoded)
