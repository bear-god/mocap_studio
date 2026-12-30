"""测试用的 Worker 子进程客户端：按行收发 stdio JSON-lines。"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
from typing import Any


class WorkerClosed(RuntimeError):
    pass


class WorkerProcess:
    def __init__(self, argv: list[str], *, cwd: str, env: dict[str, str]) -> None:
        self.proc = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self._lines: queue.Queue[bytes | None] = queue.Queue()
        self._stderr: list[bytes] = []
        self._stdout_thread = threading.Thread(target=self._pump_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=self._pump_stderr, daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _pump_stdout(self) -> None:
        assert self.proc.stdout is not None
        try:
            for line in self.proc.stdout:
                self._lines.put(line)
        finally:
            self._lines.put(None)

    def _pump_stderr(self) -> None:
        assert self.proc.stderr is not None
        for chunk in iter(lambda: self.proc.stderr.read(4096), b""):
            self._stderr.append(chunk)

    def send_raw(self, data: bytes) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def send(self, message: dict[str, Any]) -> None:
        self.send_raw((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))

    def next_line(self, timeout: float = 10.0) -> bytes:
        line = self._lines.get(timeout=timeout)
        if line is None:
            self._lines.put(None)
            raise WorkerClosed("worker closed stdout")
        return line

    def expect_silent(self, timeout: float = 0.3) -> None:
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty:
            return
        if line is None:
            self._lines.put(None)
            raise AssertionError("worker exited while expected to stay silent")
        raise AssertionError(f"unexpected worker output: {line!r}")

    def next_message(self, timeout: float = 10.0) -> dict[str, Any]:
        line = self.next_line(timeout=timeout)
        if not line.endswith(b"\n"):
            raise AssertionError(f"protocol line missing newline: {line!r}")
        payload = line[:-1]
        if b"\n" in payload:
            raise AssertionError(f"protocol line contains embedded newline: {line!r}")
        text = payload.decode("utf-8")
        message = json.loads(text)
        if not isinstance(message, dict):
            raise AssertionError(f"protocol line is not a JSON object: {text!r}")
        return message

    def collect_until(self, predicate, *, timeout: float = 20.0) -> list[dict[str, Any]]:
        messages = []
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"did not observe expected message; got {messages!r}")
            message = self.next_message(timeout=remaining)
            messages.append(message)
            if predicate(message):
                return messages

    def assert_no_line(self, timeout: float = 0.3) -> None:
        self.expect_silent(timeout=timeout)

    def stderr_bytes(self) -> bytes:
        return b"".join(self._stderr)

    def wait(self, timeout: float = 15.0) -> int:
        code = self.proc.wait(timeout=timeout)
        self._stdout_thread.join(timeout=2.0)
        self._stderr_thread.join(timeout=2.0)
        return code

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        try:
            self.proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            pass
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
