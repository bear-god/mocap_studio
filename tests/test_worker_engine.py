"""Worker Engine 装载与相机后端解析测试（无需 torch/GPU）。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from worker.engine import (
    PI4_CODE_FILES,
    EngineLoadError,
    WorkerEngine,
    load_engine,
    resolve_camera_backend,
)


def _write_pi4(root: Path, *, weight: bool = True, code: bool = True,
               weight_bytes: bytes = b"weights") -> None:
    if weight:
        path = root / "ckpts" / "pi4" / "model.safetensors"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(weight_bytes)
    if code:
        for rel in PI4_CODE_FILES:
            path = root / "third_party" / "pi4_camera" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# stub\n", encoding="utf-8")


def test_camera_resolution_prefers_pi4_when_weight_and_code_ready(tmp_path):
    _write_pi4(tmp_path)
    assert resolve_camera_backend(tmp_path, pycolmap_importable=lambda: True) == "pi4"
    assert resolve_camera_backend(tmp_path, pycolmap_importable=lambda: False) == "pi4"


@pytest.mark.parametrize("weight, code, weight_bytes", [
    (False, True, b"x"),
    (True, False, b"x"),
    (True, True, b""),
])
def test_camera_resolution_falls_back_to_simplevo(tmp_path, weight, code, weight_bytes):
    _write_pi4(tmp_path, weight=weight, code=code, weight_bytes=weight_bytes)
    assert resolve_camera_backend(tmp_path, pycolmap_importable=lambda: True) == "simplevo"
    assert resolve_camera_backend(tmp_path, pycolmap_importable=lambda: False) == "static"


def test_camera_resolution_defaults_to_static_without_pycolmap(tmp_path, monkeypatch):
    monkeypatch.setattr("worker.engine._pycolmap_importable", lambda: False)
    assert resolve_camera_backend(tmp_path) == "static"


def test_load_engine_requires_engine_root(monkeypatch):
    monkeypatch.delenv("MOCAP_ENGINE_ROOT", raising=False)
    with pytest.raises(EngineLoadError) as excinfo:
        load_engine()
    assert "MOCAP_ENGINE_ROOT" in str(excinfo.value)


def test_load_engine_reports_missing_files(tmp_path):
    with pytest.raises(EngineLoadError) as excinfo:
        load_engine(str(tmp_path))
    message = str(excinfo.value)
    for expected in (
        "flowhmr_latest.ckpt",
        "yolo26m.pt",
        "model.ckpt",
        "mhr_model.pt",
        "model.npz",
        "smpl_neutral_J_regressor.pt",
    ):
        assert expected in message


def test_load_engine_rejects_nonexistent_root(tmp_path):
    missing = tmp_path / "nope"
    with pytest.raises(EngineLoadError) as excinfo:
        load_engine(str(missing))
    assert "nope" in str(excinfo.value)


def test_worker_engine_wraps_upstream_interface(tmp_path):
    class FakeInner:
        def __init__(self):
            self.pipeline = SimpleNamespace()
            self.calls = []

        def process_video(self, video_path, output_dir, **kwargs):
            self.calls.append((video_path, output_dir, kwargs))
            return str(Path(output_dir) / "input")

    inner = FakeInner()
    engine = WorkerEngine(
        inner,
        engine_root=tmp_path,
        camera_backend="simplevo",
        detector="yolo26m",
        device="cpu",
    )
    assert engine.camera_backend == "simplevo"
    assert engine.detector == "yolo26m"
    assert engine.device == "cpu"
    assert engine.body_model_path == str(
        tmp_path / "assets" / "body_models" / "smplh" / "neutral" / "model.npz"
    )

    engine.set_steps(20)
    assert inner.pipeline.validation_steps == 20

    callback = lambda *args: None
    cancel = lambda: None
    result = engine.process_video(
        "/runs/r/input.mp4", "/runs/r/work",
        seed=0, cfg_scale=1.0, max_frames=900,
        static_camera=False, camera_backend="simplevo",
        detector_backend="yolo26m", person_selector=None,
        progress_callback=callback, cancel_check=cancel,
    )
    assert result == "/runs/r/work/input"
    video_path, output_dir, kwargs = inner.calls[0]
    assert (video_path, output_dir) == ("/runs/r/input.mp4", "/runs/r/work")
    assert kwargs["seed"] == 0
    assert kwargs["cfg_scale"] == 1.0
    assert kwargs["max_frames"] == 900
    assert kwargs["static_camera"] is False
    assert kwargs["camera_backend"] == "simplevo"
    assert kwargs["detector_backend"] == "yolo26m"
    assert kwargs["person_selector"] is None
    assert kwargs["progress_callback"] is callback
    assert kwargs["cancel_check"] is cancel
    assert kwargs["sam_chunk_size"] == 16
