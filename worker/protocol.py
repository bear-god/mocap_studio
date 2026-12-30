"""Worker stdio JSON-lines 协议的常量、命令校验与事件构造。

本模块只依赖标准库，供协议循环、运行器与测试共用，不导入 torch 或 Engine。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

PROTOCOL_VERSION = 1
MAX_LINE_BYTES = 1024 * 1024
MAX_MESSAGE_CHARS = 500

STAGE_NAMES: tuple[str, ...] = (
    "detection",
    "camera",
    "feature_extract",
    "generation",
    "glb_export",
)
CAMERA_BACKENDS: tuple[str, ...] = ("pi4", "vggt", "simplevo", "static")
DEVICES: tuple[str, ...] = ("cuda", "cpu")
COMMAND_TYPES = frozenset({"load", "run", "cancel", "shutdown", "ping"})

FIXED_PARAMS: dict[str, Any] = {
    "seed": 0,
    "cfg_scale": 1.0,
    "steps": 20,
    "max_frames": 900,
    "detector": "yolo26m",
    "camera": "auto",
    "person_selection": "auto",
}

CMD_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
RUN_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
INPUT_NAME_RE = re.compile(r"^input\.(mp4|mov)$")

_STAGE_DEFAULT_MESSAGES = {
    "detection": "Detection done",
    "camera": "Camera ready",
    "feature_extract": "Feature extraction done",
    "generation": "Generation complete",
    "glb_export": "GLB exported",
}
_STAGE_START_MESSAGES = {
    "detection": "Starting detection",
    "camera": "Starting camera",
    "feature_extract": "Starting feature extraction",
    "generation": "Starting generation",
    "glb_export": "Exporting GLB",
}


class ParamsError(ValueError):
    """`run` 命令的 `params` 与契约 §1.2 的固定参数不一致。"""


class ProtocolViolation(Exception):
    """命令无法按契约接受；携带应回发的 `error` 事件字段。"""

    def __init__(self, code: str, message: str, *, fatal: bool = False,
                 cmd_id: str | None = None, run_id: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.fatal = fatal
        self.cmd_id = cmd_id
        self.run_id = run_id


@dataclass(frozen=True)
class RunParams:
    """契约 §1.2 规定的固定 Run 参数。"""

    seed: int = 0
    cfg_scale: float = 1.0
    steps: int = 20
    max_frames: int = 900
    detector: str = "yolo26m"
    camera: str = "auto"
    person_selection: str = "auto"

    @classmethod
    def from_message(cls, payload: object) -> "RunParams":
        """校验 `run.params`：键集合与值类型都必须与 §1.2 完全一致。"""
        if not isinstance(payload, Mapping):
            raise ParamsError("params must be an object")
        keys = set(payload.keys())
        expected_keys = set(FIXED_PARAMS)
        missing = sorted(expected_keys - keys)
        extra = sorted(keys - expected_keys)
        if missing or extra:
            detail = []
            if missing:
                detail.append(f"missing={','.join(missing)}")
            if extra:
                detail.append(f"extra={','.join(str(k) for k in extra)}")
            raise ParamsError("params keys must match the contract: " + "; ".join(detail))

        seed = payload["seed"]
        if isinstance(seed, bool) or not isinstance(seed, int) or seed != 0:
            raise ParamsError("params.seed must be the integer 0")
        cfg_scale = payload["cfg_scale"]
        if isinstance(cfg_scale, bool) or type(cfg_scale) is not float or cfg_scale != 1.0:
            raise ParamsError("params.cfg_scale must be the float 1.0")
        steps = payload["steps"]
        if isinstance(steps, bool) or not isinstance(steps, int) or steps != 20:
            raise ParamsError("params.steps must be the integer 20")
        max_frames = payload["max_frames"]
        if isinstance(max_frames, bool) or not isinstance(max_frames, int) or max_frames != 900:
            raise ParamsError("params.max_frames must be the integer 900")
        detector = payload["detector"]
        if not isinstance(detector, str) or detector != "yolo26m":
            raise ParamsError("params.detector must be 'yolo26m'")
        camera = payload["camera"]
        if not isinstance(camera, str) or camera != "auto":
            raise ParamsError("params.camera must be 'auto'")
        person_selection = payload["person_selection"]
        if not isinstance(person_selection, str) or person_selection != "auto":
            raise ParamsError("params.person_selection must be 'auto'")
        return cls()

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "cfg_scale": self.cfg_scale,
            "steps": self.steps,
            "max_frames": self.max_frames,
            "detector": self.detector,
            "camera": self.camera,
            "person_selection": self.person_selection,
        }


@dataclass(frozen=True)
class LoadCommand:
    cmd_id: str


@dataclass(frozen=True)
class RunCommand:
    cmd_id: str
    run_id: str
    video_path: str
    output_dir: str
    params: RunParams


@dataclass(frozen=True)
class CancelCommand:
    cmd_id: str
    run_id: str


@dataclass(frozen=True)
class ShutdownCommand:
    cmd_id: str


@dataclass(frozen=True)
class PingCommand:
    cmd_id: str


Command = LoadCommand | RunCommand | CancelCommand | ShutdownCommand | PingCommand


def valid_cmd_id(value: object) -> bool:
    return isinstance(value, str) and bool(CMD_ID_RE.fullmatch(value))


def valid_run_id(value: object) -> bool:
    return isinstance(value, str) and bool(RUN_ID_RE.fullmatch(value))


def utc_timestamp() -> str:
    """当前 UTC 时间，契约 §2.2 的毫秒精度 RFC 3339 `Z` 格式。"""
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def sanitize_message(value: object, *, default: str = "") -> str:
    """规整运行期文本为单行 ASCII 且不超过 500 字符。"""
    text = "" if value is None else str(value)
    text = text.encode("ascii", "replace").decode("ascii")
    text = "".join(ch if " " <= ch <= "~" else " " for ch in text)
    text = " ".join(text.split())
    if not text:
        return default
    return text[:MAX_MESSAGE_CHARS]


def parse_json_object(text: str) -> dict[str, Any] | None:
    """解析一行 JSON；拒绝 NaN/Infinity、非对象与多余内容。"""
    def _reject_constant(token: str) -> Any:
        raise ValueError(f"non-standard JSON constant: {token}")

    try:
        value = json.loads(text, parse_constant=_reject_constant)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def encode_message(message: Mapping[str, Any]) -> str:
    return json.dumps(message, ensure_ascii=False, allow_nan=False)


def _validate_run_paths(video_path: str, output_dir: str, run_id: str,
                        output_root: str | None) -> str | None:
    if not os.path.isabs(output_dir):
        return "output_dir must be an absolute path"
    if not os.path.isdir(output_dir):
        return f"output_dir does not exist or is not a directory: {output_dir}"
    if not os.access(output_dir, os.W_OK | os.X_OK):
        return f"output_dir is not writable: {output_dir}"
    if output_root is not None:
        expected = os.path.realpath(os.path.join(os.path.abspath(output_root), "runs", run_id))
        if os.path.realpath(output_dir) != expected:
            return "output_dir must equal <MOCAP_OUTPUT_DIR>/runs/<run_id>"
    if not os.path.isabs(video_path):
        return "video_path must be an absolute path"
    name = os.path.basename(video_path)
    if not INPUT_NAME_RE.fullmatch(name):
        return "video_path must be named input.mp4 or input.mov"
    if not os.path.isfile(video_path):
        return f"video_path does not exist: {video_path}"
    if not os.access(video_path, os.R_OK):
        return f"video_path is not readable: {video_path}"
    expected_video = os.path.realpath(os.path.join(output_dir, name))
    if os.path.realpath(video_path) != expected_video:
        return "video_path must equal <output_dir>/input.<ext>"
    return None


def parse_command(message: Mapping[str, Any], *, output_root: str | None = None,
                  engine_loaded: bool = True, run_active: bool = False) -> Command:
    """把 JSON 对象校验为契约命令；失败抛出带 `error` 字段的 `ProtocolViolation`。

    `run` 命令先判定 Engine 是否就绪与是否已有活动 Run，再做参数与路径校验，
    因此 `load` 之前的 `run` 即使路径无效也返回 `engine_not_loaded`。
    """
    raw_cmd_id = message.get("cmd_id")
    echo_cmd_id = raw_cmd_id if valid_cmd_id(raw_cmd_id) else None

    version = message.get("protocol_version")
    if isinstance(version, bool) or not isinstance(version, int) or version != PROTOCOL_VERSION:
        raise ProtocolViolation(
            "unsupported_protocol_version",
            f"Unsupported protocol_version: {version!r}; expected {PROTOCOL_VERSION}",
            fatal=True,
            cmd_id=echo_cmd_id,
        )

    kind = message.get("type")
    if not isinstance(kind, str) or kind not in COMMAND_TYPES:
        raise ProtocolViolation(
            "invalid_message",
            f"Unknown or missing command type: {kind!r}",
            cmd_id=echo_cmd_id,
        )

    if not valid_cmd_id(raw_cmd_id):
        raise ProtocolViolation(
            "invalid_message",
            "Command requires cmd_id matching [A-Za-z0-9._-]{1,64}",
            cmd_id=None,
        )
    cmd_id = raw_cmd_id

    if kind == "load":
        return LoadCommand(cmd_id=cmd_id)
    if kind == "shutdown":
        return ShutdownCommand(cmd_id=cmd_id)
    if kind == "ping":
        return PingCommand(cmd_id=cmd_id)

    if kind == "cancel":
        run_id = message.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            raise ProtocolViolation(
                "invalid_message",
                "cancel requires a non-empty string run_id",
                cmd_id=cmd_id,
            )
        return CancelCommand(cmd_id=cmd_id, run_id=run_id)

    run_id = message.get("run_id")
    if not valid_run_id(run_id):
        raise ProtocolViolation(
            "invalid_message",
            "run requires a lowercase UUID v4 run_id",
            cmd_id=cmd_id,
        )
    if not engine_loaded:
        raise ProtocolViolation(
            "engine_not_loaded", "Engine is not loaded yet",
            cmd_id=cmd_id, run_id=run_id,
        )
    if run_active:
        raise ProtocolViolation(
            "run_in_progress", "A run is already in progress",
            cmd_id=cmd_id, run_id=run_id,
        )
    video_path = message.get("video_path")
    output_dir = message.get("output_dir")
    if not isinstance(video_path, str) or not isinstance(output_dir, str):
        raise ProtocolViolation(
            "invalid_params",
            "run requires string video_path and output_dir",
            cmd_id=cmd_id,
            run_id=run_id,
        )
    try:
        params = RunParams.from_message(message.get("params"))
    except ParamsError as exc:
        raise ProtocolViolation(
            "invalid_params", str(exc), cmd_id=cmd_id, run_id=run_id,
        ) from exc
    path_error = _validate_run_paths(video_path, output_dir, run_id, output_root)
    if path_error is not None:
        raise ProtocolViolation(
            "invalid_params", path_error, cmd_id=cmd_id, run_id=run_id,
        )
    return RunCommand(
        cmd_id=cmd_id,
        run_id=run_id,
        video_path=video_path,
        output_dir=output_dir,
        params=params,
    )


def error_message(cmd_id: str | None, code: str, message: str, *,
                  fatal: bool = False, run_id: str | None = None) -> dict[str, Any]:
    return {
        "type": "error",
        "protocol_version": PROTOCOL_VERSION,
        "cmd_id": cmd_id,
        "run_id": run_id,
        "code": code,
        "message": sanitize_message(message, default=code),
        "fatal": bool(fatal),
        "timestamp": utc_timestamp(),
    }


def ready_message(cmd_id: str, *, worker_version: str, camera_backend: str,
                  detector: str, device: str) -> dict[str, Any]:
    return {
        "type": "ready",
        "protocol_version": PROTOCOL_VERSION,
        "cmd_id": cmd_id,
        "worker_version": worker_version,
        "engine": {
            "camera_backend": camera_backend,
            "detector": detector,
            "device": device,
        },
        "timestamp": utc_timestamp(),
    }


def pong_message(cmd_id: str) -> dict[str, Any]:
    return {
        "type": "pong",
        "protocol_version": PROTOCOL_VERSION,
        "cmd_id": cmd_id,
        "timestamp": utc_timestamp(),
    }


def stage_message(run_id: str, stage: str, status: str, progress: int,
                  message: str) -> dict[str, Any]:
    return {
        "type": "stage",
        "protocol_version": PROTOCOL_VERSION,
        "run_id": run_id,
        "stage": stage,
        "status": status,
        "progress": int(progress),
        "message": sanitize_message(message, default=stage),
        "timestamp": utc_timestamp(),
    }


def done_message(cmd_id: str, run_id: str, status: str, *,
                 error: Mapping[str, Any] | None = None,
                 num_frames: int | None = None,
                 fps: int | None = None,
                 duration_ms: int = 0,
                 artifacts: Mapping[str, Any] | None = None) -> dict[str, Any]:
    payload_error = None
    if error is not None:
        payload_error = {
            "code": str(error["code"]),
            "message": sanitize_message(error.get("message"), default=str(error["code"])),
        }
    if status == "succeeded" and fps is None:
        fps = 30
    return {
        "type": "done",
        "protocol_version": PROTOCOL_VERSION,
        "cmd_id": cmd_id,
        "run_id": run_id,
        "status": status,
        "error": payload_error,
        "num_frames": num_frames,
        "fps": fps,
        "duration_ms": int(duration_ms),
        "artifacts": dict(artifacts) if artifacts is not None else None,
        "timestamp": utc_timestamp(),
    }


def map_upstream_stage(name: object) -> str | None:
    """上游 StageName 转契约 Stage；`preprocess` / `sam_extract` 返回 None 表示吞掉。"""
    value = getattr(name, "value", name)
    if isinstance(value, str) and value in STAGE_NAMES:
        return value
    return None


class StageTracker:
    """把回调进度规整为 5 个 Stage 的单调、串行事件序列。

    每个 Stage 首事件必为 `running@0`，末事件必为 `completed@100`；旧 Stage
    的迟到回调、完成后的重复回调与倒退进度都不再上报。
    """

    def __init__(self, emit: Callable[[str, str, int, str], None]) -> None:
        self._emit = emit
        self._current_index = -1
        self._started: set[str] = set()
        self._completed: set[str] = set()
        self._last_progress: dict[str, int] = {}
        self._last_message: dict[str, str] = {}

    def report(self, stage: str, progress: object, message: object = "") -> None:
        if stage not in STAGE_NAMES:
            return
        index = STAGE_NAMES.index(stage)
        if stage in self._completed or index < self._current_index:
            return
        if index > self._current_index:
            for earlier in STAGE_NAMES[:index]:
                if earlier not in self._completed:
                    self._complete(earlier)
            self._current_index = index
        text = sanitize_message(message, default=_STAGE_START_MESSAGES[stage])
        self._ensure_started(stage, text)
        try:
            value = int(progress)
        except (TypeError, ValueError):
            value = 0
        value = max(0, min(100, value))
        if value >= 100:
            self._complete(stage, text)
        elif value > self._last_progress[stage]:
            self._last_progress[stage] = value
            self._last_message[stage] = text
            self._emit(stage, "running", value, text)

    def _ensure_started(self, stage: str, message: str) -> None:
        if stage in self._started:
            return
        self._started.add(stage)
        self._last_progress[stage] = 0
        text = message or _STAGE_START_MESSAGES[stage]
        self._last_message[stage] = text
        self._emit(stage, "running", 0, text)

    def _complete(self, stage: str, message: str | None = None) -> None:
        if stage in self._completed:
            return
        self._ensure_started(stage, message or _STAGE_START_MESSAGES[stage])
        self._completed.add(stage)
        self._last_progress[stage] = 100
        text = sanitize_message(
            message,
            default=_STAGE_DEFAULT_MESSAGES[stage],
        )
        self._last_message[stage] = text
        self._emit(stage, "completed", 100, text)
