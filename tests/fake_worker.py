"""无 torch/GPU 的 fake engine 入口，用于在子进程里测 worker.main 协议。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from tests import synthetic
from worker.engine import EngineLoadError
from worker.main import main as worker_main


def _marker(env_name: str) -> Path | None:
    value = os.environ.get(env_name)
    return Path(value) if value else None


class FakeEngine:
    camera_backend = "static"
    detector = "yolo26m"
    device = "cpu"

    def __init__(self, body_model_path: str) -> None:
        self.body_model_path = body_model_path
        self.steps = None
        self.video_path = None
        self.output_dir = None
        self.kwargs = None

    def set_steps(self, steps: int) -> None:
        self.steps = steps

    def process_video(self, video_path, output_dir, *, seed, cfg_scale, max_frames,
                      static_camera, camera_backend, detector_backend,
                      person_selector, progress_callback, cancel_check,
                      sam_chunk_size=16):
        self.video_path = video_path
        self.output_dir = output_dir
        self.kwargs = {
            "seed": seed,
            "cfg_scale": cfg_scale,
            "max_frames": max_frames,
            "static_camera": static_camera,
            "camera_backend": camera_backend,
            "detector_backend": detector_backend,
            "person_selector": person_selector,
            "sam_chunk_size": sam_chunk_size,
        }
        behavior = os.environ.get("MOCAP_FAKE_BEHAVIOR", "ok")
        print("FAKE ENGINE STDOUT NOISE", flush=True)
        print("FAKE ENGINE STDERR NOISE", file=sys.stderr, flush=True)

        if behavior == "decode_error":
            progress_callback("detection", 0, "Starting bbox extraction")
            raise ValueError(f"cannot open video: {video_path}")

        if behavior in ("fail", "fail_once"):
            if behavior == "fail_once":
                marker = _marker("MOCAP_FAKE_FAIL_MARKER")
                if marker is not None and marker.exists():
                    behavior = "ok"
            if behavior == "fail":
                progress_callback("detection", 0, "Starting bbox extraction")
                progress_callback("detection", 50, "Detecting with yolo26m")
                raise RuntimeError("CUDA out of memory")
            if behavior == "fail_once":
                marker = _marker("MOCAP_FAKE_FAIL_MARKER")
                if marker is not None:
                    marker.write_text("failed\n", encoding="utf-8")
                progress_callback("detection", 0, "Starting bbox extraction")
                progress_callback("detection", 50, "Detecting with yolo26m")
                raise RuntimeError("CUDA out of memory")

        if behavior == "no_events":
            sub_dir = Path(output_dir) / "input"
            sub_dir.mkdir(parents=True, exist_ok=True)
            synthetic.write_npz(
                sub_dir / f"input_seed{seed}_origin.npz",
                synthetic.synthetic_motion(frames=5, seed=7),
            )
            return str(sub_dir)

        progress_callback("preprocess", 10, "Preprocess")
        progress_callback("detection", 0, "Starting bbox extraction")
        progress_callback("detection", 20, "Detecting with yolo26m")
        progress_callback("detection", 100, "Bbox done")
        progress_callback("camera", 0, "Preparing static camera")
        progress_callback("camera", 100, "static camera ready")
        progress_callback("sam_extract", 50, "Internal SAM")
        progress_callback("feature_extract", 0, "Starting SAM extraction")
        progress_callback("feature_extract", 60, "SAM: 3/5 frames")
        progress_callback("feature_extract", 100, "SAM done")
        progress_callback("generation", 0, "Starting generation")

        if behavior == "cancel_once":
            marker = _marker("MOCAP_FAKE_CANCEL_MARKER")
            if marker is not None and not marker.exists():
                try:
                    for _ in range(500):
                        time.sleep(0.02)
                        cancel_check()
                except BaseException:
                    marker.write_text("cancelled\n", encoding="utf-8")
                    raise
                raise RuntimeError("cancel was never requested")

        if behavior == "hold":
            release = _marker("MOCAP_FAKE_RELEASE")
            deadline = time.monotonic() + 15.0
            while release is not None and not release.exists():
                if time.monotonic() > deadline:
                    raise TimeoutError("release file was not created")
                cancel_check()
                time.sleep(0.02)

        progress_callback("generation", 50, "ODE sampling done, exporting")
        progress_callback("generation", 100, "Generation complete")

        sub_dir = Path(output_dir) / "input"
        sub_dir.mkdir(parents=True, exist_ok=True)
        source_npz = sub_dir / f"input_seed{seed}_origin.npz"
        if behavior == "missing_npz":
            return str(sub_dir)
        if behavior == "bad_motion":
            synthetic.write_npz(source_npz, {"poses": synthetic.synthetic_motion()["poses"]})
            return str(sub_dir)
        synthetic.write_npz(source_npz, synthetic.synthetic_motion(frames=5, seed=7))
        return str(sub_dir)


def _load_fake_engine() -> FakeEngine:
    counter = _marker("MOCAP_FAKE_LOAD_COUNTER")
    if counter is not None:
        with counter.open("a", encoding="utf-8") as stream:
            stream.write("load\n")
    delay = float(os.environ.get("MOCAP_FAKE_LOAD_DELAY", "0"))
    if delay > 0:
        time.sleep(delay)
    behavior = os.environ.get("MOCAP_FAKE_LOAD_BEHAVIOR", "ok")
    if behavior == "fail":
        raise EngineLoadError("simulated load failure: missing weights")
    if behavior == "fail_once":
        marker = _marker("MOCAP_FAKE_LOAD_MARKER")
        if marker is not None and not marker.exists():
            marker.write_text("failed\n", encoding="utf-8")
            raise EngineLoadError("simulated load failure: missing weights")
    return FakeEngine(os.environ.get("MOCAP_FAKE_BODY_MODEL", ""))


def main() -> int:
    return worker_main(engine_loader=_load_fake_engine)


if __name__ == "__main__":
    raise SystemExit(main())
