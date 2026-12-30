"""Runner 编排测试：固定参数调用、Stage 事件、原子产物与错误码映射。"""

from __future__ import annotations

import hashlib
import time
from enum import Enum
from pathlib import Path

import pytest

from tests import glb_reader, synthetic
from worker.protocol import RunParams
from worker.runner import RunCancelled, run


class UpstreamStage(str, Enum):
    PREPROCESS = "preprocess"
    DETECTION = "detection"
    CAMERA = "camera"
    SAM_EXTRACT = "sam_extract"
    FEATURE_EXTRACT = "feature_extract"
    GENERATION = "generation"


@pytest.fixture(scope="module")
def body_model_path(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("body")
    path = directory / "model.npz"
    synthetic.write_npz(path, synthetic.synthetic_body_model())
    return path


def _run_dir(tmp_path: Path) -> tuple[Path, Path]:
    run_dir = tmp_path / "runs" / "3f2b1c9e-8a4d-4f6b-9c0e-1d2a3b4c5d6e"
    run_dir.mkdir(parents=True)
    video = run_dir / "input.mp4"
    video.write_bytes(b"fake video bytes")
    return run_dir, video


class FakeEngine:
    camera_backend = "static"
    detector = "yolo26m"
    device = "cpu"

    def __init__(self, body_model_path: Path, behavior: str = "ok", flags=None):
        self.body_model_path = str(body_model_path)
        self.behavior = behavior
        self.flags = flags if flags is not None else {}
        self.steps = None
        self.calls = []

    def set_steps(self, steps: int) -> None:
        self.steps = steps

    def process_video(self, video_path, output_dir, *, seed, cfg_scale, max_frames,
                      static_camera, camera_backend, detector_backend,
                      person_selector, progress_callback, cancel_check,
                      sam_chunk_size=16):
        self.calls.append({
            "video_path": video_path,
            "output_dir": output_dir,
            "seed": seed,
            "cfg_scale": cfg_scale,
            "max_frames": max_frames,
            "static_camera": static_camera,
            "camera_backend": camera_backend,
            "detector_backend": detector_backend,
            "person_selector": person_selector,
            "progress_callback": progress_callback,
            "cancel_check": cancel_check,
            "sam_chunk_size": sam_chunk_size,
        })
        if self.behavior == "decode_error":
            raise ValueError(f"cannot open video: {video_path}")
        progress_callback(UpstreamStage.PREPROCESS, 10, "Preprocess")
        progress_callback(UpstreamStage.DETECTION, 0, "Starting bbox extraction")
        progress_callback(UpstreamStage.DETECTION, 50, "Detecting with yolo26m")
        progress_callback(UpstreamStage.DETECTION, 100, "Bbox done")
        progress_callback(UpstreamStage.CAMERA, 100, "static camera ready")
        progress_callback(UpstreamStage.SAM_EXTRACT, 30, "sam_extract")
        progress_callback(UpstreamStage.FEATURE_EXTRACT, 60, "SAM: 6/6 frames")
        progress_callback(UpstreamStage.FEATURE_EXTRACT, 100, "SAM done")
        progress_callback(UpstreamStage.GENERATION, 0, "Starting generation")
        if self.behavior == "cancel":
            self.flags["cancel"] = True
            cancel_check()
        progress_callback(UpstreamStage.GENERATION, 100, "Generation complete")

        sub_dir = Path(output_dir) / "input"
        sub_dir.mkdir(parents=True, exist_ok=True)
        source_npz = sub_dir / f"input_seed{seed}_origin.npz"
        if self.behavior == "missing_npz":
            return str(sub_dir)
        if self.behavior == "bad_motion":
            synthetic.write_npz(source_npz, {"poses": synthetic.synthetic_motion()["poses"]})
            return str(sub_dir)
        synthetic.write_npz(source_npz, synthetic.synthetic_motion(frames=6, seed=2))
        return str(sub_dir)


def _call_runner(tmp_path, body_model_path, behavior="ok", cancel_requested=None):
    run_dir, video = _run_dir(tmp_path)
    flags = {}
    engine = FakeEngine(body_model_path, behavior=behavior, flags=flags)
    events = []
    state = {"cancel_checks": 0}

    def cancel_check():
        state["cancel_checks"] += 1
        if cancel_requested is not None and cancel_requested(flags):
            raise RunCancelled("cancelled by test")

    outcome = run(
        engine,
        run_id=run_dir.name,
        video_path=str(video),
        output_dir=str(run_dir),
        params=RunParams(),
        cancel_check=cancel_check,
        on_stage=lambda *args: events.append(args),
        started_monotonic=time.monotonic(),
    )
    return run_dir, video, engine, events, outcome, state


def test_successful_run_writes_atomic_artifacts_and_all_five_stages(tmp_path, body_model_path):
    run_dir, video, engine, events, outcome, state = _call_runner(tmp_path, body_model_path)

    assert engine.steps == 20
    call = engine.calls[0]
    assert call["video_path"] == str(video)
    assert call["output_dir"] == str(run_dir / "work")
    assert call["seed"] == 0
    assert call["cfg_scale"] == 1.0
    assert call["max_frames"] == 900
    assert call["static_camera"] is True
    assert call["camera_backend"] == "static"
    assert call["detector_backend"] == "yolo26m"
    assert call["person_selector"] is None
    assert call["sam_chunk_size"] == 16
    assert callable(call["progress_callback"]) and callable(call["cancel_check"])

    assert [event[0] for event in events] == [
        "detection", "detection", "detection",
        "camera", "camera",
        "feature_extract", "feature_extract", "feature_extract",
        "generation", "generation",
        "glb_export", "glb_export",
    ]
    for name in ("detection", "camera", "feature_extract", "generation", "glb_export"):
        own = [event for event in events if event[0] == name]
        assert own[0][1:] == ("running", 0, own[0][3])
        assert own[-1][1:] == ("completed", 100, own[-1][3])
        progress = [event[2] for event in own]
        assert progress == sorted(progress)

    assert outcome.status == "succeeded"
    assert outcome.error is None
    assert outcome.num_frames == 6
    assert outcome.fps == 30
    assert isinstance(outcome.duration_ms, int) and outcome.duration_ms >= 0
    assert set(outcome.artifacts) == {"glb", "npz"}

    npz_path = run_dir / "motion.npz"
    glb_path = run_dir / "motion.glb"
    assert npz_path.is_file() and glb_path.is_file()
    assert npz_path.read_bytes() == (
        run_dir / "work" / "input" / "input_seed0_origin.npz"
    ).read_bytes()
    assert not list(run_dir.glob("*.tmp"))

    glb_doc, _ = glb_reader.parse_glb(glb_path.read_bytes())
    assert len(glb_doc["skins"][0]["joints"]) == 52
    assert glb_doc["animations"][0]["name"] == "motion"

    for kind, filename, path in (
        ("glb", "motion.glb", glb_path),
        ("npz", "motion.npz", npz_path),
    ):
        info = outcome.artifacts[kind]
        assert info["file"] == filename
        assert info["size_bytes"] == path.stat().st_size
        assert info["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_decode_error_maps_to_invalid_input_and_logs_traceback(tmp_path, body_model_path, capsys):
    run_dir, _, engine, events, outcome, _ = _call_runner(
        tmp_path, body_model_path, behavior="decode_error"
    )
    assert outcome.status == "failed"
    assert outcome.error["code"] == "invalid_input"
    assert "cannot open video" in outcome.error["message"]
    assert outcome.artifacts is None and outcome.num_frames is None and outcome.fps is None
    assert events == []
    assert not (run_dir / "motion.npz").exists()
    captured = capsys.readouterr()
    assert "Traceback (most recent call last)" in captured.err
    assert "ValueError: cannot open video" in captured.err


def test_missing_npz_maps_to_motion_missing(tmp_path, body_model_path):
    run_dir, _, _, events, outcome, _ = _call_runner(
        tmp_path, body_model_path, behavior="missing_npz"
    )
    assert outcome.status == "failed"
    assert outcome.error["code"] == "motion_missing"
    assert outcome.artifacts is None
    assert "glb_export" not in [event[0] for event in events]
    assert not (run_dir / "motion.glb").exists()


def test_glb_export_error_code_is_propagated(tmp_path, body_model_path):
    run_dir, _, _, events, outcome, _ = _call_runner(
        tmp_path, body_model_path, behavior="bad_motion"
    )
    assert outcome.status == "failed"
    assert outcome.error["code"] == "motion_invalid"
    glb_events = [event for event in events if event[0] == "glb_export"]
    assert glb_events == [("glb_export", "running", 0, glb_events[0][3])]
    assert not (run_dir / "motion.glb").exists()


def test_cancel_outcome_is_not_a_failure(tmp_path, body_model_path, capsys):
    run_dir, _, _, events, outcome, state = _call_runner(
        tmp_path, body_model_path, behavior="cancel",
        cancel_requested=lambda flags: flags.get("cancel", False),
    )
    assert outcome.status == "cancelled"
    assert outcome.error is None
    assert outcome.artifacts is None and outcome.num_frames is None
    assert isinstance(outcome.duration_ms, int) and outcome.duration_ms >= 0
    assert state["cancel_checks"] >= 1
    generation = [event for event in events if event[0] == "generation"]
    assert generation[-1][1] == "running"
    assert "glb_export" not in [event[0] for event in events]
    assert not (run_dir / "motion.npz").exists()
    assert "Traceback" not in capsys.readouterr().err
