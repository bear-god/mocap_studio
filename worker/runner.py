"""单个 Run 的推理编排：调用 `process_video`、原子落盘 npz 并导出 GLB。

失败统一映射为 `RunOutcome{status:"failed"}`，不向协议循环抛异常；取消通过
`cancel_check` 抛出 `RunCancelled` 协作中止。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .glb import GlbExportError, export_npz_to_glb
from .protocol import (
    RunParams,
    StageTracker,
    map_upstream_stage,
    sanitize_message,
)


class RunCancelled(Exception):
    """Run 在阶段回调或 ODE step 回调处检测到取消请求。"""


class RunFailure(Exception):
    """带契约错误码的 Run 失败。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class RunOutcome:
    status: str
    error: dict[str, str] | None
    num_frames: int | None
    fps: int | None
    duration_ms: int
    artifacts: dict[str, dict[str, Any]] | None


def _elapsed_ms(started_monotonic: float) -> int:
    return max(0, int((time.monotonic() - started_monotonic) * 1000))


def _classify_inference_error(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}".lower()
    if "ffmpeg not found" in text:
        return "inference_failed"
    if isinstance(exc, (ValueError, FileNotFoundError, RuntimeError)):
        if any(token in text for token in ("video", "frame", "decode", "transcod")):
            return "invalid_input"
    if isinstance(exc, OSError):
        return "write_failed" if any(
            token in text for token in ("write", "space", "permission", "read-only")
        ) else "inference_failed"
    return "inference_failed"


def _atomic_copy(source: Path, target: Path) -> None:
    temporary = target.with_name(target.name + ".tmp")
    try:
        with source.open("rb") as reader, temporary.open("wb") as writer:
            shutil.copyfileobj(reader, writer, length=1024 * 1024)
            writer.flush()
            os.fsync(writer.fileno())
        os.replace(temporary, target)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _read_num_frames(npz_path: Path) -> int:
    with np.load(npz_path, allow_pickle=False) as data:
        if "num_frames" in data.files:
            value = int(np.asarray(data["num_frames"]).reshape(-1)[0])
            if value >= 1:
                return value
        return int(data["poses"].shape[0])


def _artifact_info(path: Path, filename: str) -> dict[str, Any]:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return {
        "file": filename,
        "size_bytes": path.stat().st_size,
        "sha256": digest.hexdigest(),
    }


def run(engine: Any, *, run_id: str, video_path: str, output_dir: str,
        params: RunParams, cancel_check: Callable[[], None],
        on_stage: Callable[[str, str, int, str], None],
        started_monotonic: float) -> RunOutcome:
    """执行一个 Run；`on_stage` 接收规整后的 5 阶段事件 `(stage, status, progress, message)`。"""
    tracker = StageTracker(on_stage)

    def progress_callback(stage: object, progress: object, description: object) -> None:
        name = map_upstream_stage(stage)
        if name is not None:
            tracker.report(name, progress, description)

    outcome_error: dict[str, str] | None = None
    try:
        cancel_check()
        try:
            engine.set_steps(params.steps)
        except Exception as exc:
            raise RunFailure(
                "internal_error", f"Engine step configuration failed: {type(exc).__name__}: {exc}"
            ) from exc

        run_dir = Path(output_dir)
        work_root = run_dir / "work"
        try:
            sub_dir = engine.process_video(
                video_path,
                str(work_root),
                seed=params.seed,
                cfg_scale=params.cfg_scale,
                max_frames=params.max_frames,
                static_camera=(engine.camera_backend == "static"),
                camera_backend=engine.camera_backend,
                detector_backend=params.detector,
                person_selector=None,
                progress_callback=progress_callback,
                cancel_check=cancel_check,
                sam_chunk_size=16,
            )
        except RunCancelled:
            raise
        except RunFailure:
            raise
        except Exception as exc:
            raise RunFailure(
                _classify_inference_error(exc),
                f"{type(exc).__name__}: {exc}",
            ) from exc

        cancel_check()
        if sub_dir:
            sub_path = Path(sub_dir)
        else:
            sub_path = work_root / Path(video_path).stem
        source_npz = sub_path / f"{Path(video_path).stem}_seed{params.seed}_origin.npz"
        if not source_npz.is_file():
            raise RunFailure("motion_missing", f"Generation output not found: {source_npz}")

        motion_npz = run_dir / "motion.npz"
        motion_glb = run_dir / "motion.glb"
        try:
            _atomic_copy(source_npz, motion_npz)
        except OSError as exc:
            raise RunFailure("write_failed", f"Cannot write motion.npz: {exc}") from exc

        cancel_check()
        tracker.report("glb_export", 0, "Exporting GLB")
        body_model_path = getattr(engine, "body_model_path", None)
        if not body_model_path:
            root = os.environ.get("MOCAP_ENGINE_ROOT")
            body_model_path = (
                os.path.join(root, "assets/body_models/smplh/neutral/model.npz") if root else ""
            )
        try:
            export_npz_to_glb(motion_npz, body_model_path, motion_glb)
        except GlbExportError as exc:
            raise RunFailure(exc.code, f"{type(exc).__name__}: {exc}") from exc
        except OSError as exc:
            raise RunFailure("write_failed", f"Cannot write motion.glb: {exc}") from exc
        except Exception as exc:
            raise RunFailure("glb_export_failed", f"{type(exc).__name__}: {exc}") from exc

        try:
            glb_size = motion_glb.stat().st_size
            tracker.report("glb_export", 100, f"GLB written ({glb_size} bytes)")
            num_frames = _read_num_frames(motion_npz)
            artifacts = {
                "glb": _artifact_info(motion_glb, "motion.glb"),
                "npz": _artifact_info(motion_npz, "motion.npz"),
            }
        except RunFailure:
            raise
        except Exception as exc:
            raise RunFailure(
                "internal_error", f"Artifact finalization failed: {type(exc).__name__}: {exc}"
            ) from exc
        return RunOutcome(
            status="succeeded",
            error=None,
            num_frames=num_frames,
            fps=30,
            duration_ms=_elapsed_ms(started_monotonic),
            artifacts=artifacts,
        )
    except RunCancelled:
        return RunOutcome(
            status="cancelled",
            error=None,
            num_frames=None,
            fps=None,
            duration_ms=_elapsed_ms(started_monotonic),
            artifacts=None,
        )
    except RunFailure as exc:
        traceback.print_exc()
        outcome_error = {
            "code": exc.code,
            "message": sanitize_message(exc.message, default=exc.code),
        }
    except Exception as exc:
        traceback.print_exc()
        outcome_error = {
            "code": "internal_error",
            "message": sanitize_message(
                f"{type(exc).__name__}: {exc}", default="internal_error"
            ),
        }
    return RunOutcome(
        status="failed",
        error=outcome_error,
        num_frames=None,
        fps=None,
        duration_ms=_elapsed_ms(started_monotonic),
        artifacts=None,
    )
