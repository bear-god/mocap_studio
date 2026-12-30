"""Worker 进程入口：stdio JSON-lines 协议循环、stdout 纪律与日志分流。"""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import __version__
from . import engine as engine_module
from . import protocol
from .engine import EngineLoadError
from .protocol import (
    CancelCommand,
    LoadCommand,
    PingCommand,
    RunCommand,
    RunParams,
    ShutdownCommand,
)
from .runner import RunCancelled, RunOutcome
from .runner import run as run_inference

REPO_ROOT = Path(__file__).resolve().parents[1]
SHUTDOWN_JOIN_SECONDS = 10.0


class _ProtocolWriter:
    """只写启动时 `dup` 出的原始 stdout，线程安全地逐行发送协议 JSON。"""

    def __init__(self, fd: int) -> None:
        self._stream = os.fdopen(fd, "w", buffering=1, encoding="utf-8", newline="\n")
        self._lock = threading.Lock()

    def send(self, message: dict[str, Any]) -> None:
        line = protocol.encode_message(message)
        with self._lock:
            self._stream.write(line + "\n")
            self._stream.flush()

    def flush(self) -> None:
        with self._lock:
            try:
                self._stream.flush()
            except Exception:
                pass


class _LogRouter:
    """把进程 fd 1/fd 2 在 `worker.log` 与当前 Run 的 `log.txt` 之间切换。"""

    def __init__(self, output_root: Path) -> None:
        self.output_root = output_root
        self.worker_log = output_root / "worker.log"

    def _redirect(self, path: Path) -> None:
        sys.stdout.flush()
        sys.stderr.flush()
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            os.dup2(fd, 1)
            os.dup2(fd, 2)
        finally:
            if fd > 2:
                os.close(fd)

    def redirect_worker_log(self) -> None:
        self._redirect(self.worker_log)

    def enter_run(self, log_path: Path) -> None:
        self._redirect(log_path)

    def leave_run(self) -> None:
        self._redirect(self.worker_log)


@dataclass
class _ActiveRun:
    cmd_id: str
    run_id: str
    video_path: str
    output_dir: str
    params: RunParams
    cancel_event: threading.Event
    started_monotonic: float
    thread: threading.Thread | None = None

    def raise_if_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise RunCancelled("run cancelled by protocol request")


def _elapsed_ms(started_monotonic: float) -> int:
    return max(0, int((time.monotonic() - started_monotonic) * 1000))


def _format_engine_load_error(exc: BaseException) -> str:
    base = str(exc) or "unknown load failure"
    if isinstance(exc, EngineLoadError):
        text = f"Engine load failed: {base}"
    else:
        text = f"Engine load failed: {type(exc).__name__}: {base}"
    return protocol.sanitize_message(text, default="Engine load failed")


def _read_line(stream: Any) -> tuple[bytes | None, bool]:
    """读一行（不含换行）；返回 `(line, too_long)`，EOF 返回 `(None, False)`。"""
    raw = stream.readline(protocol.MAX_LINE_BYTES + 1)
    if not raw:
        return None, False
    if raw.endswith(b"\n"):
        line = raw[:-1]
        if line.endswith(b"\r"):
            line = line[:-1]
        if len(line) > protocol.MAX_LINE_BYTES:
            return b"", True
        return line, False
    if len(raw) > protocol.MAX_LINE_BYTES:
        while True:
            rest = stream.readline(65536)
            if not rest or rest.endswith(b"\n"):
                break
        return b"", True
    if raw.endswith(b"\r"):
        raw = raw[:-1]
    return raw, False


class Worker:
    def __init__(self, *, output_root: Path, engine_loader: Callable[[], Any],
                 writer: _ProtocolWriter, logs: _LogRouter) -> None:
        self.output_root = output_root
        self.engine_loader = engine_loader
        self.writer = writer
        self.logs = logs
        self._lock = threading.RLock()
        self._state = "idle"
        self._engine: Any = None
        self._active_run: _ActiveRun | None = None
        self._closing = False
        self._fatal_stderr_fd: int | None = None

    def set_fatal_stderr_fd(self, fd: int | None) -> None:
        self._fatal_stderr_fd = fd

    def serve(self, stdin: Any) -> int:
        while True:
            line, too_long = _read_line(stdin)
            if too_long:
                self.writer.send(protocol.error_message(
                    None, "invalid_message", "Protocol line exceeds the 1 MiB limit",
                ))
                continue
            if line is None:
                self._begin_shutdown()
                return 0
            exit_code = self._handle_line(line)
            if exit_code is not None:
                return exit_code

    def _record_fatal_traceback(self, tb: str) -> None:
        try:
            sys.stderr.write(tb)
            sys.stderr.flush()
        except Exception:
            pass
        if self._fatal_stderr_fd is not None:
            try:
                os.write(self._fatal_stderr_fd, tb.encode("utf-8", "replace"))
            except OSError:
                pass

    def _handle_line(self, raw: bytes) -> int | None:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            self.writer.send(protocol.error_message(
                None, "invalid_message", "Protocol line is not valid UTF-8",
            ))
            return None
        message = protocol.parse_json_object(text)
        if message is None:
            self.writer.send(protocol.error_message(
                None, "invalid_message", "Protocol line is not a JSON object",
            ))
            return None
        with self._lock:
            engine_loaded = self._engine is not None and self._state in ("ready", "running")
            run_active = self._active_run is not None or self._state == "running"
        try:
            command = protocol.parse_command(
                message,
                output_root=str(self.output_root),
                engine_loaded=engine_loaded,
                run_active=run_active,
            )
        except protocol.ProtocolViolation as exc:
            self.writer.send(protocol.error_message(
                exc.cmd_id, exc.code, exc.message, fatal=exc.fatal, run_id=exc.run_id,
            ))
            return 1 if exc.fatal else None

        if isinstance(command, LoadCommand):
            self._handle_load(command)
        elif isinstance(command, PingCommand):
            self.writer.send(protocol.pong_message(command.cmd_id))
        elif isinstance(command, ShutdownCommand):
            self._begin_shutdown()
            return 0
        elif isinstance(command, RunCommand):
            self._handle_run(command)
        elif isinstance(command, CancelCommand):
            self._handle_cancel(command)
        return None

    def _handle_load(self, command: LoadCommand) -> None:
        with self._lock:
            if self._state in ("ready", "running") and self._engine is not None:
                self.writer.send(self._ready_message(command.cmd_id, self._engine))
                return
            if self._state == "loading":
                return
            self._state = "loading"
            thread = threading.Thread(
                target=self._load_worker, args=(command.cmd_id,),
                name="engine-load", daemon=True,
            )
            thread.start()

    def _ready_message(self, cmd_id: str, engine: Any) -> dict[str, Any]:
        return protocol.ready_message(
            cmd_id,
            worker_version=__version__,
            camera_backend=engine.camera_backend,
            detector=engine.detector,
            device=engine.device,
        )

    def _load_worker(self, cmd_id: str) -> None:
        try:
            engine = self.engine_loader()
        except BaseException as exc:
            tb = traceback.format_exc()
            sys.stderr.write(tb)
            sys.stderr.flush()
            with self._lock:
                if self._state == "loading":
                    self._state = "idle"
                    self._engine = None
                closing = self._closing
            if not closing:
                self.writer.send(protocol.error_message(
                    cmd_id, "engine_load_failed", _format_engine_load_error(exc),
                    fatal=False, run_id=None,
                ))
            return
        with self._lock:
            self._engine = engine
            if self._state == "loading":
                self._state = "ready"
            if self._closing:
                return
            self.writer.send(self._ready_message(cmd_id, engine))

    def _handle_run(self, command: RunCommand) -> None:
        with self._lock:
            if self._engine is None or self._state not in ("ready", "running"):
                self.writer.send(protocol.error_message(
                    command.cmd_id, "engine_not_loaded", "Engine is not loaded yet",
                    fatal=False, run_id=command.run_id,
                ))
                return
            if self._active_run is not None or self._state == "running":
                self.writer.send(protocol.error_message(
                    command.cmd_id, "run_in_progress", "A run is already in progress",
                    fatal=False, run_id=command.run_id,
                ))
                return
            self._state = "running"
            run = _ActiveRun(
                cmd_id=command.cmd_id,
                run_id=command.run_id,
                video_path=command.video_path,
                output_dir=command.output_dir,
                params=command.params,
                cancel_event=threading.Event(),
                started_monotonic=time.monotonic(),
            )
            run.thread = threading.Thread(
                target=self._run_worker, args=(run,), name="run", daemon=True,
            )
            self._active_run = run
            run.thread.start()

    def _handle_cancel(self, command: CancelCommand) -> None:
        with self._lock:
            active = self._active_run
            if active is not None and active.run_id == command.run_id:
                active.cancel_event.set()
                return
            run_id_for_error = command.run_id if protocol.valid_run_id(command.run_id) else None
            self.writer.send(protocol.error_message(
                command.cmd_id, "unknown_run",
                f"Run {command.run_id} is not the active run",
                fatal=False, run_id=run_id_for_error,
            ))

    def _begin_shutdown(self) -> None:
        with self._lock:
            self._closing = True
            active = self._active_run
            if active is not None:
                active.cancel_event.set()
        if active is not None and active.thread is not None:
            active.thread.join(timeout=SHUTDOWN_JOIN_SECONDS)

    def _stage_emitter(self, run: _ActiveRun) -> Callable[[str, str, int, str], None]:
        def on_stage(stage: str, status: str, progress: int, message: str) -> None:
            print(f"[stage] {stage} {status} {progress} {message}", flush=True)
            self.writer.send(protocol.stage_message(
                run.run_id, stage, status, progress, message,
            ))
        return on_stage

    def _run_worker(self, run: _ActiveRun) -> None:
        outcome: RunOutcome | None = None
        log_entered = False
        log_path = Path(run.output_dir) / "log.txt"
        try:
            try:
                self.logs.enter_run(log_path)
                log_entered = True
            except OSError as exc:
                sys.stderr.write(traceback.format_exc())
                sys.stderr.flush()
                outcome = RunOutcome(
                    status="failed",
                    error={
                        "code": "write_failed",
                        "message": protocol.sanitize_message(
                            f"Cannot open run log {log_path}: {exc}", default="write_failed"
                        ),
                    },
                    num_frames=None,
                    fps=None,
                    duration_ms=_elapsed_ms(run.started_monotonic),
                    artifacts=None,
                )
            if outcome is None:
                print(f"=== run {run.run_id} start {protocol.utc_timestamp()} ===", flush=True)
                try:
                    outcome = run_inference(
                        self._engine,
                        run_id=run.run_id,
                        video_path=run.video_path,
                        output_dir=run.output_dir,
                        params=run.params,
                        cancel_check=run.raise_if_cancelled,
                        on_stage=self._stage_emitter(run),
                        started_monotonic=run.started_monotonic,
                    )
                except BaseException as exc:
                    tb = traceback.format_exc()
                    sys.stderr.write(tb)
                    sys.stderr.flush()
                    outcome = RunOutcome(
                        status="failed",
                        error={
                            "code": "internal_error",
                            "message": protocol.sanitize_message(
                                f"{type(exc).__name__}: {exc}", default="internal_error"
                            ),
                        },
                        num_frames=None,
                        fps=None,
                        duration_ms=_elapsed_ms(run.started_monotonic),
                        artifacts=None,
                    )
                print(
                    f"=== run {run.run_id} end status={outcome.status} "
                    f"duration_ms={outcome.duration_ms} ===",
                    flush=True,
                )
            if log_entered:
                try:
                    self.logs.leave_run()
                except OSError:
                    sys.stderr.write(traceback.format_exc())
                    sys.stderr.flush()
            done = protocol.done_message(
                run.cmd_id, run.run_id, outcome.status,
                error=outcome.error,
                num_frames=outcome.num_frames,
                fps=outcome.fps,
                duration_ms=outcome.duration_ms,
                artifacts=outcome.artifacts,
            )
            with self._lock:
                self.writer.send(done)
                if self._active_run is run:
                    self._active_run = None
                if self._state == "running":
                    self._state = "ready"
        except BaseException:
            tb = traceback.format_exc()
            try:
                sys.stderr.write(tb)
                sys.stderr.flush()
            except Exception:
                pass
            try:
                if log_entered:
                    self.logs.leave_run()
            except Exception:
                pass
            duration_ms = _elapsed_ms(run.started_monotonic)
            fallback = protocol.done_message(
                run.cmd_id, run.run_id, "failed",
                error={"code": "internal_error", "message": "Run worker crashed"},
                duration_ms=duration_ms,
            )
            with self._lock:
                try:
                    self.writer.send(fallback)
                except Exception:
                    pass
                if self._active_run is run:
                    self._active_run = None
                if self._state == "running":
                    self._state = "ready"


def main(*, engine_loader: Callable[[], Any] | None = None) -> int:
    """Worker 进程入口；`engine_loader` 供测试注入 fake engine。"""
    proto_fd = os.dup(1)
    fatal_stderr_fd = os.dup(2)
    writer = _ProtocolWriter(proto_fd)
    try:
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except Exception:
        pass

    output_env = os.environ.get("MOCAP_OUTPUT_DIR")
    output_root = Path(output_env).expanduser() if output_env else (REPO_ROOT / "output")
    output_root = output_root.resolve()
    try:
        output_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        tb = traceback.format_exc()
        try:
            os.write(fatal_stderr_fd, tb.encode("utf-8", "replace"))
        except OSError:
            pass
        try:
            writer.send(protocol.error_message(
                None, "internal_error",
                f"Cannot prepare output directory: {exc}", fatal=True,
            ))
        except Exception:
            pass
        os.close(fatal_stderr_fd)
        return 1

    logs = _LogRouter(output_root)
    try:
        logs.redirect_worker_log()
    except OSError as exc:
        tb = traceback.format_exc()
        try:
            os.write(fatal_stderr_fd, tb.encode("utf-8", "replace"))
        except OSError:
            pass
        try:
            writer.send(protocol.error_message(
                None, "internal_error",
                f"Cannot open worker log: {exc}", fatal=True,
            ))
        except Exception:
            pass
        os.close(fatal_stderr_fd)
        return 1

    if engine_loader is None:
        engine_loader = lambda: engine_module.load_engine()

    worker = Worker(
        output_root=output_root,
        engine_loader=engine_loader,
        writer=writer,
        logs=logs,
    )
    worker.set_fatal_stderr_fd(fatal_stderr_fd)
    try:
        exit_code = worker.serve(sys.stdin.buffer)
        writer.flush()
        return exit_code
    except BaseException as exc:
        tb = traceback.format_exc()
        worker._record_fatal_traceback(tb)
        try:
            writer.send(protocol.error_message(
                None, "internal_error",
                f"Worker internal error: {type(exc).__name__}: {exc}", fatal=True,
            ))
        except Exception:
            pass
        writer.flush()
        return 1
    finally:
        try:
            os.close(fatal_stderr_fd)
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
