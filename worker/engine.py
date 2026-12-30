"""FlowHMR Engine 装载、相机后端解析与 `process_video` 适配。

torch 与 `flowhmr` 只在 `load_engine` 内部延迟导入，导入本模块不加载模型。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Callable

from .protocol import FIXED_PARAMS

CKPT_REL = "checkpoints/flowhmr_latest/flowhmr_latest.ckpt"
CFG_REL = "checkpoints/flowhmr_latest/config.yml"
FALLBACK_CFG_REL = "configs/base/model_basic05B.yml"
BODY_MODEL_REL = "assets/body_models/smplh/neutral/model.npz"
PI4_WEIGHT_REL = "ckpts/pi4/model.safetensors"
PI4_CODE_FILES: tuple[str, ...] = (
    "encoder.py",
    "decoder.py",
    "layers.py",
    "heads/camera.py",
    "heads/metric.py",
)
REQUIRED_ENGINE_FILES: tuple[str, ...] = (
    CKPT_REL,
    "ckpts/yolo26m/yolo26m.pt",
    "ckpts/sam-3d-body-dinov3/model.ckpt",
    "ckpts/sam-3d-body-dinov3/assets/mhr_model.pt",
    BODY_MODEL_REL,
    "assets/body_models/smpl_neutral_J_regressor.pt",
    "assets/motion_stats.json",
)
REQUIRED_ENGINE_DIRS: tuple[str, ...] = ("third_party/sam-3d-body",)


class EngineLoadError(RuntimeError):
    """Engine 无法装载；`message` 是可直接写入 `engine_load_failed` 的诊断文本。"""


def _pi4_ready(root: Path) -> bool:
    weight = root / PI4_WEIGHT_REL
    try:
        if not weight.is_file() or weight.stat().st_size <= 0:
            return False
    except OSError:
        return False
    code_dir = root / "third_party" / "pi4_camera"
    return all((code_dir / rel).is_file() for rel in PI4_CODE_FILES)


def _pycolmap_importable() -> bool:
    try:
        import pycolmap  # noqa: F401
    except Exception:
        return False
    return True


def resolve_camera_backend(engine_root: str | os.PathLike[str], *,
                           pycolmap_importable: Callable[[], bool] | None = None) -> str:
    """按契约 §1.3 解析相机后端：Pi4 就绪 → `pi4`，否则 pycolmap 可导入 → `simplevo`，否则 `static`。"""
    root = Path(engine_root)
    if _pi4_ready(root):
        return "pi4"
    checker = pycolmap_importable or _pycolmap_importable
    if checker():
        return "simplevo"
    return "static"


def _missing_files(root: Path) -> list[str]:
    missing = [rel for rel in REQUIRED_ENGINE_FILES if not (root / rel).is_file()]
    missing += [rel for rel in REQUIRED_ENGINE_DIRS if not (root / rel).is_dir()]
    if not (root / CFG_REL).is_file() and not (root / FALLBACK_CFG_REL).is_file():
        missing.append(CFG_REL)
    return missing


class WorkerEngine:
    """对上游 `V2MInferenceEngine` 的薄适配，固定参数下调用 `process_video`。"""

    def __init__(self, inner: Any, *, engine_root: str | os.PathLike[str],
                 camera_backend: str, detector: str, device: str) -> None:
        self._inner = inner
        self._engine_root = Path(engine_root)
        self.camera_backend = camera_backend
        self.detector = detector
        self.device = device

    @property
    def body_model_path(self) -> str:
        return str(self._engine_root / BODY_MODEL_REL)

    def set_steps(self, steps: int) -> None:
        self._inner.pipeline.validation_steps = int(steps)

    def process_video(self, video_path: str, output_dir: str, *, seed: int,
                      cfg_scale: float, max_frames: int, static_camera: bool,
                      camera_backend: str, detector_backend: str,
                      person_selector: Callable | None,
                      progress_callback: Callable | None,
                      cancel_check: Callable | None,
                      sam_chunk_size: int = 16) -> str:
        return self._inner.process_video(
            video_path,
            output_dir,
            seed=seed,
            cfg_scale=cfg_scale,
            max_frames=max_frames,
            static_camera=static_camera,
            camera_backend=camera_backend,
            detector_backend=detector_backend,
            person_selector=person_selector,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
            sam_chunk_size=sam_chunk_size,
        )


def load_engine(engine_root: str | os.PathLike[str] | None = None, *,
                detector: str = "yolo26m") -> WorkerEngine:
    """校验运行时文件并构建 `V2MInferenceEngine`；任何失败抛出 `EngineLoadError`。"""
    raw_root = engine_root if engine_root is not None else os.environ.get("MOCAP_ENGINE_ROOT")
    if not raw_root:
        raise EngineLoadError("MOCAP_ENGINE_ROOT is not set")
    root = Path(raw_root).expanduser()
    if not root.is_dir():
        raise EngineLoadError(f"MOCAP_ENGINE_ROOT directory not found: {root}")
    root = root.resolve()

    missing = _missing_files(root)
    if missing:
        raise EngineLoadError(
            f"Missing required engine files under {root}: {', '.join(missing)}"
        )

    camera_backend = resolve_camera_backend(root)
    cfg_rel = CFG_REL if (root / CFG_REL).is_file() else FALLBACK_CFG_REL

    root_text = str(root)
    if root_text not in sys.path:
        sys.path.insert(0, root_text)
    # 上游默认资产路径（assets/...、ckpts/...）相对包根解析。
    os.chdir(root_text)

    try:
        import torch
        from flowhmr.pipeline.v2m_inference import V2MInferenceEngine
    except Exception as exc:
        raise EngineLoadError(
            f"Cannot import FlowHMR runtime: {type(exc).__name__}: {exc}"
        ) from exc

    device = "cuda" if torch.cuda.is_available() else "cpu"
    try:
        inner = V2MInferenceEngine.build(
            ckpt=str(root / CKPT_REL),
            model_cfg_path=str(root / cfg_rel),
            device=device,
            validation_steps=FIXED_PARAMS["steps"],
            postprocess=False,
            detector_backend=detector,
        )
    except Exception as exc:
        raise EngineLoadError(
            f"V2MInferenceEngine.build failed: {type(exc).__name__}: {exc}"
        ) from exc

    return WorkerEngine(
        inner,
        engine_root=root,
        camera_backend=camera_backend,
        detector=detector,
        device=device,
    )
