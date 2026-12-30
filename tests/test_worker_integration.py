"""真实 FlowHMR Engine 的 Worker 端到端集成测试（slow，默认不运行）。"""

from __future__ import annotations

import hashlib
import os
import shutil
import time
import uuid
from pathlib import Path

import numpy as np
import pytest

from tests import glb_reader
from tests.worker_client import WorkerClosed, WorkerProcess
from worker import protocol
from worker.engine import resolve_camera_backend

ROOT = Path(__file__).resolve().parents[1]
ENGINE_PYTHON = ROOT / "engine" / ".venv" / "bin" / "python"
ENGINE_ROOT = ROOT / "engine" / "flowhmr"
EXAMPLE_VIDEO = ENGINE_ROOT / "assets" / "example" / "example.mp4"
BODY_MODEL = ENGINE_ROOT / "assets" / "body_models" / "smplh" / "neutral" / "model.npz"

pytestmark = pytest.mark.slow


def _engine_ready() -> bool:
    return (
        ENGINE_PYTHON.is_file()
        and ENGINE_ROOT.is_dir()
        and EXAMPLE_VIDEO.is_file()
        and BODY_MODEL.is_file()
    )


def _assert_stage_stream(messages: list[dict], run_id: str) -> None:
    assert all(message["run_id"] == run_id for message in messages)
    assert all("cmd_id" not in message for message in messages)
    names = []
    for message in messages:
        assert message["type"] == "stage"
        assert message["protocol_version"] == 1
        assert "timestamp" in message
        name = message["stage"]
        if not names or names[-1] != name:
            names.append(name)
    assert names == list(protocol.STAGE_NAMES)
    for name in protocol.STAGE_NAMES:
        own = [message for message in messages if message["stage"] == name]
        assert own[0]["status"] == "running" and own[0]["progress"] == 0
        assert own[-1]["status"] == "completed" and own[-1]["progress"] == 100
        progress = [message["progress"] for message in own]
        assert progress == sorted(progress)
        for message in own:
            assert message["status"] in ("running", "completed")
            if message["status"] == "running":
                assert 0 <= message["progress"] < 100
            else:
                assert message["progress"] == 100
            assert message["message"] and "\n" not in message["message"]
            assert len(message["message"]) <= 500
            assert message["message"].isascii()


@pytest.mark.skipif(not _engine_ready(), reason="provisioned FlowHMR engine is not available")
def test_real_engine_run_example_video(tmp_path):
    output_root = tmp_path
    run_id = str(uuid.uuid4())
    run_dir = output_root / "runs" / run_id
    run_dir.mkdir(parents=True)
    shutil.copyfile(EXAMPLE_VIDEO, run_dir / "input.mp4")

    env = os.environ.copy()
    env.update({
        "MOCAP_ENGINE_ROOT": str(ENGINE_ROOT.resolve()),
        "MOCAP_OUTPUT_DIR": str(output_root),
        "PYTHONPATH": str(ROOT),
    })
    worker = WorkerProcess(
        [str(ENGINE_PYTHON), "-m", "worker.main"],
        cwd=str(ROOT),
        env=env,
    )
    try:
        worker.send({"type": "load", "protocol_version": 1, "cmd_id": "cmd-load"})
        ready = worker.next_message(timeout=300)
        assert ready["type"] == "ready"
        assert ready["cmd_id"] == "cmd-load"
        assert ready["protocol_version"] == 1
        assert ready["worker_version"]
        assert set(ready["engine"]) == {"camera_backend", "detector", "device"}
        assert ready["engine"]["camera_backend"] == resolve_camera_backend(ENGINE_ROOT.resolve())
        assert ready["engine"]["detector"] == "yolo26m"
        assert ready["engine"]["device"] in ("cuda", "cpu")

        params = protocol.RunParams().to_dict()
        run_cmd = {
            "type": "run",
            "protocol_version": 1,
            "cmd_id": "cmd-run",
            "run_id": run_id,
            "video_path": str(run_dir / "input.mp4"),
            "output_dir": str(run_dir),
            "params": params,
        }
        worker.send(run_cmd)
        messages = worker.collect_until(
            lambda message: message.get("type") == "done", timeout=600,
        )
        stage_messages = [message for message in messages if message["type"] == "stage"]
        assert len(stage_messages) + 1 == len(messages)
        _assert_stage_stream(stage_messages, run_id)

        done = messages[-1]
        assert done["type"] == "done"
        assert done["protocol_version"] == 1
        assert done["cmd_id"] == "cmd-run"
        assert done["run_id"] == run_id
        assert done["status"] == "succeeded"
        assert done["error"] is None
        assert done["num_frames"] == 151
        assert done["fps"] == 30
        assert isinstance(done["duration_ms"], int) and done["duration_ms"] >= 0
        artifacts = done["artifacts"]
        assert set(artifacts) == {"glb", "npz"}
        for kind, filename in (("glb", "motion.glb"), ("npz", "motion.npz")):
            info = artifacts[kind]
            path = run_dir / filename
            assert info["file"] == filename
            content = path.read_bytes()
            assert info["size_bytes"] == len(content)
            assert info["sha256"] == hashlib.sha256(content).hexdigest()

        with np.load(run_dir / "motion.npz", allow_pickle=False) as motion:
            assert motion["poses"].shape == (151, 52, 3)
            assert motion["trans"].shape == (151, 3)
            assert motion["betas"].shape == (1, 16)
            assert int(np.asarray(motion["num_frames"]).reshape(-1)[0]) == 151
            assert np.isfinite(motion["poses"]).all()

        glb_bytes = (run_dir / "motion.glb").read_bytes()
        assert glb_bytes[:4] == b"glTF"
        document, _binary = glb_reader.parse_glb(glb_bytes)
        assert document["asset"]["version"] == "2.0"
        assert len(document["skins"][0]["joints"]) == 52
        assert document["animations"][0]["name"] == "motion"
        sampler = document["animations"][0]["samplers"][0]
        assert document["accessors"][sampler["input"]]["count"] == 151

        log_text = (run_dir / "log.txt").read_text(encoding="utf-8")
        assert f"=== run {run_id} start " in log_text
        assert f"=== run {run_id} end status=succeeded duration_ms={done['duration_ms']} ===" in log_text
        assert "=== Step 1: Bbox ===" in log_text
        assert "Traceback" not in log_text

        worker.send({"type": "ping", "protocol_version": 1, "cmd_id": "cmd-ping"})
        pong = worker.next_message(timeout=15)
        assert pong["type"] == "pong" and pong["cmd_id"] == "cmd-ping"

        worker.send({"type": "shutdown", "protocol_version": 1, "cmd_id": "cmd-stop"})
        assert worker.wait(timeout=15) == 0
        with pytest.raises(WorkerClosed):
            worker.next_line(timeout=5)
    finally:
        worker.close()
