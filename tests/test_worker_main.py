"""Worker stdio JSON-lines 协议的 fake-engine 端到端测试（无需 torch/GPU）。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import uuid
from pathlib import Path

import pytest

from tests import synthetic
from tests.worker_client import WorkerClosed, WorkerProcess
from worker import protocol

ROOT = Path(__file__).resolve().parents[1]
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


@pytest.fixture(scope="module")
def body_model(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("fake-body") / "model.npz"
    synthetic.write_npz(path, synthetic.synthetic_body_model())
    return path


@pytest.fixture
def start_worker(tmp_path, body_model):
    workers: list[WorkerProcess] = []

    def start(behavior: str = "ok", **extra_env: str) -> WorkerProcess:
        env = os.environ.copy()
        env.pop("MOCAP_ENGINE_ROOT", None)
        env.update({
            "MOCAP_OUTPUT_DIR": str(tmp_path),
            "MOCAP_FAKE_BODY_MODEL": str(body_model),
            "MOCAP_FAKE_BEHAVIOR": behavior,
            "PYTHONPATH": str(ROOT),
        })
        env.update({key: str(value) for key, value in extra_env.items()})
        worker = WorkerProcess(
            [sys.executable, "-m", "tests.fake_worker"],
            cwd=str(ROOT),
            env=env,
        )
        workers.append(worker)
        return worker

    yield start
    for worker in workers:
        worker.close()


def _prepare_run(tmp_path: Path, *, run_id: str | None = None,
                 cmd_id: str | None = None, ext: str = "mp4"):
    run_id = run_id or str(uuid.uuid4())
    cmd_id = cmd_id or f"cmd-{uuid.uuid4().hex[:8]}"
    run_dir = tmp_path / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    video = run_dir / f"input.{ext}"
    video.write_bytes(b"fake input video")
    command = {
        "type": "run",
        "protocol_version": 1,
        "cmd_id": cmd_id,
        "run_id": run_id,
        "video_path": str(video),
        "output_dir": str(run_dir),
        "params": protocol.RunParams().to_dict(),
    }
    return run_id, run_dir, command


def _assert_envelope(message: dict, kind: str) -> None:
    assert message["type"] == kind
    assert message["protocol_version"] == 1
    assert TS_RE.fullmatch(message["timestamp"]), message["timestamp"]


def _assert_error(message: dict, code: str, *, fatal: bool = False,
                  cmd_id: str | None = ..., run_id: str | None = ...) -> None:
    _assert_envelope(message, "error")
    assert message["code"] == code
    assert message["fatal"] is fatal
    assert message["message"] and "\n" not in message["message"]
    assert len(message["message"]) <= 500
    if cmd_id is not ...:
        assert message["cmd_id"] == cmd_id
    if run_id is not ...:
        assert message["run_id"] == run_id
    assert set(message) == {
        "type", "protocol_version", "cmd_id", "run_id", "code", "message",
        "fatal", "timestamp",
    }


def _assert_stage_stream(stage_messages: list[dict], run_id: str,
                         *, require_all: bool = True) -> None:
    assert all(message["run_id"] == run_id for message in stage_messages)
    assert all("cmd_id" not in message for message in stage_messages)
    names = []
    for message in stage_messages:
        _assert_envelope(message, "stage")
        name = message["stage"]
        if not names or names[-1] != name:
            names.append(name)
    assert "preprocess" not in names and "sam_extract" not in names
    expected_order = [name for name in protocol.STAGE_NAMES if name in names]
    assert names == expected_order
    if require_all:
        assert names == list(protocol.STAGE_NAMES)
    for name in names:
        own = [message for message in stage_messages if message["stage"] == name]
        assert own[0]["status"] == "running" and own[0]["progress"] == 0
        assert own[-1]["status"] == "completed" and own[-1]["progress"] == 100
        progress = [message["progress"] for message in own]
        assert progress == sorted(progress)
        for message in own:
            assert message["message"] and "\n" not in message["message"]
            assert len(message["message"]) <= 500
            assert message["message"].isascii()


def _assert_done_succeeded(message: dict, *, cmd_id: str, run_id: str,
                           run_dir: Path, num_frames: int = 5) -> None:
    _assert_envelope(message, "done")
    assert message["cmd_id"] == cmd_id
    assert message["run_id"] == run_id
    assert message["status"] == "succeeded"
    assert message["error"] is None
    assert message["num_frames"] == num_frames
    assert message["fps"] == 30
    assert isinstance(message["duration_ms"], int) and message["duration_ms"] >= 0
    artifacts = message["artifacts"]
    assert set(artifacts) == {"glb", "npz"}
    for kind, filename in (("glb", "motion.glb"), ("npz", "motion.npz")):
        info = artifacts[kind]
        assert info["file"] == filename
        path = run_dir / filename
        assert path.is_file()
        content = path.read_bytes()
        assert info["size_bytes"] == len(content)
        assert info["sha256"] == hashlib.sha256(content).hexdigest()


def _send_load(worker: WorkerProcess, cmd_id: str = "cmd-load") -> dict:
    worker.send({"type": "load", "protocol_version": 1, "cmd_id": cmd_id})
    return worker.next_message(timeout=15)


def test_load_run_ping_shutdown_and_stdout_discipline(start_worker, tmp_path):
    counter = tmp_path / "load-count.txt"
    worker = start_worker("ok", MOCAP_FAKE_LOAD_COUNTER=str(counter))
    worker.expect_silent(0.3)

    worker.send({"type": "ping", "protocol_version": 1, "cmd_id": "cmd-ping0"})
    pong = worker.next_message()
    _assert_envelope(pong, "pong")
    assert pong["cmd_id"] == "cmd-ping0"

    ready = _send_load(worker, "cmd-load1")
    _assert_envelope(ready, "ready")
    assert ready["cmd_id"] == "cmd-load1"
    assert ready["worker_version"] == "0.1.0"
    assert ready["engine"] == {
        "camera_backend": "static",
        "detector": "yolo26m",
        "device": "cpu",
    }
    assert counter.read_text(encoding="utf-8").splitlines() == ["load"]

    worker.send({"type": "load", "protocol_version": 1, "cmd_id": "cmd-load2"})
    ready2 = worker.next_message(timeout=5)
    _assert_envelope(ready2, "ready")
    assert ready2["cmd_id"] == "cmd-load2"
    assert ready2["engine"] == ready["engine"]
    assert counter.read_text(encoding="utf-8").splitlines() == ["load"]

    run_id, run_dir, run_cmd = _prepare_run(tmp_path)
    worker.send(run_cmd)
    messages = worker.collect_until(lambda msg: msg.get("type") == "done", timeout=20)
    done = messages[-1]
    stage_messages = [msg for msg in messages if msg["type"] == "stage"]
    assert len(stage_messages) + 1 == len(messages)
    _assert_stage_stream(stage_messages, run_id)
    _assert_done_succeeded(done, cmd_id=run_cmd["cmd_id"], run_id=run_id, run_dir=run_dir)
    assert (run_dir / "work" / "input" / "input_seed0_origin.npz").is_file()

    log_text = (run_dir / "log.txt").read_text(encoding="utf-8")
    assert f"=== run {run_id} start " in log_text
    assert f"=== run {run_id} end status=succeeded duration_ms={done['duration_ms']} ===" in log_text
    assert "FAKE ENGINE STDOUT NOISE" in log_text
    assert "FAKE ENGINE STDERR NOISE" in log_text
    assert "[stage] detection running 0" in log_text
    assert (tmp_path / "worker.log").is_file()

    worker.send({"type": "ping", "protocol_version": 1, "cmd_id": "cmd-ping1"})
    pong = worker.next_message()
    assert pong["type"] == "pong" and pong["cmd_id"] == "cmd-ping1"

    worker.send({"type": "shutdown", "protocol_version": 1, "cmd_id": "cmd-stop"})
    assert worker.wait(timeout=10) == 0
    with pytest.raises(WorkerClosed):
        worker.next_line(timeout=5)
    assert worker.stderr_bytes() == b""


def test_run_before_load_and_engine_load_failure_retry(start_worker, tmp_path):
    load_marker = tmp_path / "load-fail.marker"
    counter = tmp_path / "load-count.txt"
    worker = start_worker(
        "ok",
        MOCAP_FAKE_LOAD_BEHAVIOR="fail_once",
        MOCAP_FAKE_LOAD_MARKER=str(load_marker),
        MOCAP_FAKE_LOAD_COUNTER=str(counter),
    )

    run_id, _run_dir, run_cmd = _prepare_run(tmp_path)
    early_cmd = {
        "type": "run",
        "protocol_version": 1,
        "cmd_id": "cmd-early-run",
        "run_id": run_id,
        "video_path": "/nonexistent/input.mp4",
        "output_dir": "/nonexistent",
        "params": protocol.RunParams().to_dict(),
    }
    worker.send(early_cmd)
    early = worker.next_message()
    _assert_error(early, "engine_not_loaded", cmd_id="cmd-early-run", run_id=run_id)

    worker.send({"type": "ping", "protocol_version": 1, "cmd_id": "cmd-ping0"})
    assert worker.next_message()["type"] == "pong"

    worker.send({"type": "load", "protocol_version": 1, "cmd_id": "cmd-load1"})
    failed = worker.next_message(timeout=10)
    _assert_error(failed, "engine_load_failed", cmd_id="cmd-load1", run_id=None)
    assert "simulated load failure" in failed["message"]

    worker.send({"type": "ping", "protocol_version": 1, "cmd_id": "cmd-ping1"})
    assert worker.next_message()["type"] == "pong"

    worker.send({"type": "load", "protocol_version": 1, "cmd_id": "cmd-load2"})
    ready = worker.next_message(timeout=10)
    _assert_envelope(ready, "ready")
    assert ready["cmd_id"] == "cmd-load2"
    assert counter.read_text(encoding="utf-8").splitlines() == ["load", "load"]

    worker.send({"type": "shutdown", "protocol_version": 1, "cmd_id": "cmd-stop"})
    assert worker.wait(timeout=10) == 0
    assert worker.stderr_bytes() == b""
    worker_log = (tmp_path / "worker.log").read_text(encoding="utf-8")
    assert "Traceback" in worker_log
    assert "EngineLoadError" in worker_log


def test_invalid_params_and_bad_paths_are_rejected_without_starting_run(start_worker, tmp_path):
    worker = start_worker("ok")
    _assert_envelope(_send_load(worker), "ready")

    run_id, run_dir, run_cmd = _prepare_run(tmp_path)

    bad_params = dict(run_cmd)
    bad_params["cmd_id"] = "cmd-bad-params"
    bad_params["params"] = {**protocol.RunParams().to_dict(), "seed": 1}
    worker.send(bad_params)
    _assert_error(worker.next_message(), "invalid_params",
                  cmd_id="cmd-bad-params", run_id=run_id)

    extra_key = dict(run_cmd)
    extra_key["cmd_id"] = "cmd-extra-key"
    extra_key["params"] = {**protocol.RunParams().to_dict(), "extra": True}
    worker.send(extra_key)
    _assert_error(worker.next_message(), "invalid_params",
                  cmd_id="cmd-extra-key", run_id=run_id)

    relative_video = dict(run_cmd)
    relative_video["cmd_id"] = "cmd-relative-video"
    relative_video["video_path"] = "input.mp4"
    worker.send(relative_video)
    _assert_error(worker.next_message(), "invalid_params",
                  cmd_id="cmd-relative-video", run_id=run_id)

    wrong_name = dict(run_cmd)
    wrong_name["cmd_id"] = "cmd-wrong-name"
    other = run_dir / "other.mp4"
    other.write_bytes(b"x")
    wrong_name["video_path"] = str(other)
    worker.send(wrong_name)
    _assert_error(worker.next_message(), "invalid_params",
                  cmd_id="cmd-wrong-name", run_id=run_id)

    outside_id = str(uuid.uuid4())
    outside_dir = tmp_path / "elsewhere"
    outside_dir.mkdir()
    outside_video = outside_dir / "input.mp4"
    outside_video.write_bytes(b"x")
    outside = dict(run_cmd)
    outside.update({
        "cmd_id": "cmd-outside",
        "run_id": outside_id,
        "video_path": str(outside_video),
        "output_dir": str(outside_dir),
    })
    worker.send(outside)
    _assert_error(worker.next_message(), "invalid_params",
                  cmd_id="cmd-outside", run_id=outside_id)

    worker.send({"type": "ping", "protocol_version": 1, "cmd_id": "cmd-ping"})
    assert worker.next_message()["type"] == "pong"

    worker.send(run_cmd)
    messages = worker.collect_until(lambda msg: msg.get("type") == "done", timeout=20)
    _assert_done_succeeded(messages[-1], cmd_id=run_cmd["cmd_id"], run_id=run_id, run_dir=run_dir)

    worker.send({"type": "shutdown", "protocol_version": 1, "cmd_id": "cmd-stop"})
    assert worker.wait(timeout=10) == 0


def test_failed_run_logs_traceback_and_worker_recovers(start_worker, tmp_path):
    fail_marker = tmp_path / "fail.marker"
    worker = start_worker("fail_once", MOCAP_FAKE_FAIL_MARKER=str(fail_marker))
    _assert_envelope(_send_load(worker), "ready")

    run1_id, run1_dir, run1_cmd = _prepare_run(tmp_path)
    worker.send(run1_cmd)
    messages = worker.collect_until(lambda msg: msg.get("type") == "done", timeout=20)
    done = messages[-1]
    stage_messages = [msg for msg in messages if msg["type"] == "stage"]
    assert [msg["stage"] for msg in stage_messages] == ["detection", "detection"]
    assert [msg["progress"] for msg in stage_messages] == [0, 50]
    _assert_envelope(done, "done")
    assert done["cmd_id"] == run1_cmd["cmd_id"]
    assert done["run_id"] == run1_id
    assert done["status"] == "failed"
    assert done["error"]["code"] == "inference_failed"
    assert "RuntimeError" in done["error"]["message"]
    assert "CUDA out of memory" in done["error"]["message"]
    assert "\n" not in done["error"]["message"] and len(done["error"]["message"]) <= 500
    assert done["artifacts"] is None and done["num_frames"] is None and done["fps"] is None
    assert isinstance(done["duration_ms"], int) and done["duration_ms"] >= 0

    log_text = (run1_dir / "log.txt").read_text(encoding="utf-8")
    assert f"=== run {run1_id} start " in log_text
    assert f"=== run {run1_id} end status=failed duration_ms={done['duration_ms']} ===" in log_text
    assert "Traceback (most recent call last)" in log_text
    assert "RuntimeError: CUDA out of memory" in log_text

    worker.send({"type": "ping", "protocol_version": 1, "cmd_id": "cmd-ping"})
    assert worker.next_message()["type"] == "pong"

    run2_id, run2_dir, run2_cmd = _prepare_run(tmp_path)
    worker.send(run2_cmd)
    messages2 = worker.collect_until(lambda msg: msg.get("type") == "done", timeout=20)
    _assert_done_succeeded(messages2[-1], cmd_id=run2_cmd["cmd_id"],
                           run_id=run2_id, run_dir=run2_dir)

    worker.send({"type": "shutdown", "protocol_version": 1, "cmd_id": "cmd-stop"})
    assert worker.wait(timeout=10) == 0
    assert worker.stderr_bytes() == b""


def test_concurrent_run_rejected_and_unknown_cancel(start_worker, tmp_path):
    release = tmp_path / "release.marker"
    worker = start_worker("hold", MOCAP_FAKE_RELEASE=str(release))
    _assert_envelope(_send_load(worker), "ready")

    run1_id, run1_dir, run1_cmd = _prepare_run(tmp_path)
    worker.send(run1_cmd)
    seen = worker.collect_until(
        lambda msg: msg.get("type") == "stage" and msg.get("stage") == "generation",
        timeout=15,
    )
    assert all(msg["type"] == "stage" for msg in seen)

    run2_id, _run2_dir, run2_cmd = _prepare_run(tmp_path)
    worker.send(run2_cmd)
    error = worker.next_message()
    _assert_error(error, "run_in_progress", cmd_id=run2_cmd["cmd_id"], run_id=run2_id)

    other_id = str(uuid.uuid4())
    worker.send({
        "type": "cancel", "protocol_version": 1,
        "cmd_id": "cmd-cancel-other", "run_id": other_id,
    })
    cancel_error = worker.next_message()
    _assert_error(cancel_error, "unknown_run",
                  cmd_id="cmd-cancel-other", run_id=other_id)

    release.write_text("go\n", encoding="utf-8")
    tail = worker.collect_until(lambda msg: msg.get("type") == "done", timeout=20)
    assert all(msg["type"] == "stage" for msg in tail[:-1])
    _assert_done_succeeded(tail[-1], cmd_id=run1_cmd["cmd_id"],
                           run_id=run1_id, run_dir=run1_dir)

    worker.send({"type": "shutdown", "protocol_version": 1, "cmd_id": "cmd-stop"})
    assert worker.wait(timeout=10) == 0


def test_cancel_active_run_then_worker_accepts_next_run(start_worker, tmp_path):
    cancel_marker = tmp_path / "cancel.marker"
    worker = start_worker("cancel_once", MOCAP_FAKE_CANCEL_MARKER=str(cancel_marker))
    _assert_envelope(_send_load(worker), "ready")

    unknown_id = str(uuid.uuid4())
    worker.send({
        "type": "cancel", "protocol_version": 1,
        "cmd_id": "cmd-cancel-idle", "run_id": unknown_id,
    })
    _assert_error(worker.next_message(), "unknown_run",
                  cmd_id="cmd-cancel-idle", run_id=unknown_id)

    run1_id, run1_dir, run1_cmd = _prepare_run(tmp_path)
    worker.send(run1_cmd)
    seen = worker.collect_until(
        lambda msg: msg.get("type") == "stage" and msg.get("stage") == "generation",
        timeout=15,
    )
    assert all(msg["type"] == "stage" for msg in seen)

    worker.send({
        "type": "cancel", "protocol_version": 1,
        "cmd_id": "cmd-cancel-1", "run_id": run1_id,
    })
    messages = worker.collect_until(lambda msg: msg.get("type") == "done", timeout=15)
    done = messages[-1]
    _assert_envelope(done, "done")
    assert done["cmd_id"] == run1_cmd["cmd_id"]
    assert done["run_id"] == run1_id
    assert done["status"] == "cancelled"
    assert done["error"] is None
    assert done["artifacts"] is None and done["num_frames"] is None and done["fps"] is None
    assert isinstance(done["duration_ms"], int) and done["duration_ms"] >= 0
    assert all(msg["type"] == "stage" for msg in messages[:-1])
    assert not (run1_dir / "motion.npz").exists()
    log_text = (run1_dir / "log.txt").read_text(encoding="utf-8")
    assert f"=== run {run1_id} end status=cancelled duration_ms={done['duration_ms']} ===" in log_text

    worker.send({"type": "ping", "protocol_version": 1, "cmd_id": "cmd-ping"})
    assert worker.next_message()["type"] == "pong"

    run2_id, run2_dir, run2_cmd = _prepare_run(tmp_path)
    worker.send(run2_cmd)
    messages2 = worker.collect_until(lambda msg: msg.get("type") == "done", timeout=20)
    _assert_done_succeeded(messages2[-1], cmd_id=run2_cmd["cmd_id"],
                           run_id=run2_id, run_dir=run2_dir)

    worker.send({"type": "shutdown", "protocol_version": 1, "cmd_id": "cmd-stop"})
    assert worker.wait(timeout=10) == 0
    assert worker.stderr_bytes() == b""


def test_shutdown_during_run_cancels_then_exits_zero(start_worker, tmp_path):
    cancel_marker = tmp_path / "cancel.marker"
    worker = start_worker("cancel_once", MOCAP_FAKE_CANCEL_MARKER=str(cancel_marker))
    _assert_envelope(_send_load(worker), "ready")

    run_id, _run_dir, run_cmd = _prepare_run(tmp_path)
    worker.send(run_cmd)
    worker.collect_until(
        lambda msg: msg.get("type") == "stage" and msg.get("stage") == "generation",
        timeout=15,
    )
    worker.send({"type": "shutdown", "protocol_version": 1, "cmd_id": "cmd-stop"})
    done = worker.next_message(timeout=10)
    _assert_envelope(done, "done")
    assert done["cmd_id"] == run_cmd["cmd_id"]
    assert done["run_id"] == run_id
    assert done["status"] == "cancelled"
    assert worker.wait(timeout=10) == 0
    with pytest.raises(WorkerClosed):
        worker.next_line(timeout=5)
    assert worker.stderr_bytes() == b""


def test_no_events_engine_still_yields_five_completed_stages(start_worker, tmp_path):
    worker = start_worker("no_events")
    _assert_envelope(_send_load(worker), "ready")
    run_id, run_dir, run_cmd = _prepare_run(tmp_path)
    worker.send(run_cmd)
    messages = worker.collect_until(lambda msg: msg.get("type") == "done", timeout=20)
    stage_messages = [msg for msg in messages if msg["type"] == "stage"]
    _assert_stage_stream(stage_messages, run_id)
    _assert_done_succeeded(messages[-1], cmd_id=run_cmd["cmd_id"],
                           run_id=run_id, run_dir=run_dir)
    worker.send({"type": "shutdown", "protocol_version": 1, "cmd_id": "cmd-stop"})
    assert worker.wait(timeout=10) == 0


def test_export_failure_reports_exporter_code_and_keeps_worker_usable(start_worker, tmp_path):
    worker = start_worker("bad_motion")
    _assert_envelope(_send_load(worker), "ready")
    run_id, _run_dir, run_cmd = _prepare_run(tmp_path)
    worker.send(run_cmd)
    messages = worker.collect_until(lambda msg: msg.get("type") == "done", timeout=20)
    done = messages[-1]
    assert done["status"] == "failed"
    assert done["error"]["code"] == "motion_invalid"
    assert done["artifacts"] is None
    worker.send({"type": "ping", "protocol_version": 1, "cmd_id": "cmd-ping"})
    assert worker.next_message()["type"] == "pong"
    worker.send({"type": "shutdown", "protocol_version": 1, "cmd_id": "cmd-stop"})
    assert worker.wait(timeout=10) == 0


def test_invalid_messages_are_reported_and_worker_continues(start_worker, tmp_path):
    worker = start_worker("ok")
    _assert_envelope(_send_load(worker), "ready")

    worker.send_raw(b"not json\n")
    _assert_error(worker.next_message(), "invalid_message", cmd_id=None, run_id=None)

    worker.send_raw(b'\xef\xbb\xbf{"type":"ping","protocol_version":1,"cmd_id":"bom"}\n')
    _assert_error(worker.next_message(), "invalid_message", cmd_id=None, run_id=None)

    worker.send_raw(b'{"type":"ping","protocol_version":1,"cmd_id":"nan","value":NaN}\n')
    _assert_error(worker.next_message(), "invalid_message", cmd_id=None, run_id=None)

    worker.send_raw(b'{"type":"ping","protocol_version":1,"cmd_id":"trail"} extra\n')
    _assert_error(worker.next_message(), "invalid_message", cmd_id=None, run_id=None)

    worker.send({"type": "bogus", "protocol_version": 1, "cmd_id": "cmd-unknown"})
    _assert_error(worker.next_message(), "invalid_message", cmd_id="cmd-unknown", run_id=None)

    worker.send({"type": "ping", "protocol_version": 1})
    _assert_error(worker.next_message(), "invalid_message", cmd_id=None, run_id=None)

    worker.send({"type": "ping", "protocol_version": 1, "cmd_id": "bad id!"})
    _assert_error(worker.next_message(), "invalid_message", cmd_id=None, run_id=None)

    oversized = (
        b'{"type":"ping","protocol_version":1,"cmd_id":"'
        + b"a" * (protocol.MAX_LINE_BYTES + 32)
        + b'"}\n'
    )
    worker.send_raw(oversized)
    _assert_error(worker.next_message(), "invalid_message", cmd_id=None, run_id=None)

    worker.send({"type": "ping", "protocol_version": 1, "cmd_id": "cmd-ping",
                 "unknown_field": {"ignored": True}})
    pong = worker.next_message()
    _assert_envelope(pong, "pong")
    assert pong["cmd_id"] == "cmd-ping"

    worker.send({"type": "shutdown", "protocol_version": 1, "cmd_id": "cmd-stop"})
    assert worker.wait(timeout=10) == 0
    assert worker.stderr_bytes() == b""


def test_unsupported_protocol_version_is_fatal_and_exits_1(start_worker):
    worker = start_worker("ok")
    worker.send({"type": "ping", "protocol_version": 2, "cmd_id": "cmd-v2"})
    message = worker.next_message()
    _assert_error(message, "unsupported_protocol_version", fatal=True,
                  cmd_id="cmd-v2", run_id=None)
    assert worker.wait(timeout=10) == 1
    with pytest.raises(WorkerClosed):
        worker.next_line(timeout=5)


def test_startup_failure_exits_nonzero_with_traceback_on_stderr(start_worker, tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x\n", encoding="utf-8")
    worker = start_worker("ok", MOCAP_OUTPUT_DIR=str(blocker))
    message = worker.next_message()
    _assert_error(message, "internal_error", fatal=True, cmd_id=None, run_id=None)
    assert worker.wait(timeout=10) == 1
    stderr = worker.stderr_bytes()
    assert b"Traceback (most recent call last)" in stderr
    assert b"FileExistsError" in stderr or b"OSError" in stderr
    with pytest.raises(WorkerClosed):
        worker.next_line(timeout=5)


def test_duplicate_load_while_loading_is_ignored(start_worker, tmp_path):
    counter = tmp_path / "load-count.txt"
    worker = start_worker(
        "ok",
        MOCAP_FAKE_LOAD_COUNTER=str(counter),
        MOCAP_FAKE_LOAD_DELAY="0.4",
    )
    worker.send({"type": "load", "protocol_version": 1, "cmd_id": "cmd-load1"})
    worker.send({"type": "load", "protocol_version": 1, "cmd_id": "cmd-load2"})
    ready = worker.next_message(timeout=10)
    _assert_envelope(ready, "ready")
    assert ready["cmd_id"] == "cmd-load1"
    assert counter.read_text(encoding="utf-8").splitlines() == ["load"]

    worker.send({"type": "ping", "protocol_version": 1, "cmd_id": "cmd-ping"})
    pong = worker.next_message(timeout=5)
    assert pong["type"] == "pong"
    worker.send({"type": "shutdown", "protocol_version": 1, "cmd_id": "cmd-stop"})
    assert worker.wait(timeout=10) == 0
