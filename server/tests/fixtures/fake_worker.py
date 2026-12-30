#!/usr/bin/env python3
"""Scripted fake worker implementing the v1 stdio JSON-lines protocol."""

import hashlib
import json
import os
import signal
import struct
import sys
import time
from datetime import datetime, timezone


def now_ts():
    dt = datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def send(message):
    message = dict(message)
    message.setdefault("protocol_version", 1)
    if message.get("type") not in ("load", "run", "cancel", "ping", "shutdown"):
        message.setdefault("timestamp", now_ts())
    sys.stdout.write(json.dumps(message, ensure_ascii=False, allow_nan=False) + "\n")
    sys.stdout.flush()


def load_behavior():
    path = os.path.join(os.getcwd(), "fake_worker.json")
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return {"mode": "success"}


def make_glb(run_id):
    doc = {
        "asset": {"version": "2.0", "generator": "mocap_studio", "extras": {"run_id": run_id}},
        "scene": 0,
        "scenes": [{"nodes": []}],
        "nodes": [],
    }
    json_chunk = json.dumps(doc, separators=(",", ":"), sort_keys=True).encode("utf-8")
    json_chunk += b" " * ((4 - len(json_chunk) % 4) % 4)
    total = 12 + 8 + len(json_chunk)
    return b"glTF" + struct.pack("<II", 2, total) + struct.pack("<I", len(json_chunk)) + b"JSON" + json_chunk


def make_npz(run_id):
    body = b"NPZ-PLACEHOLDER:" + run_id.encode("ascii") + b"\n"
    return body + b"0" * 512


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def write_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def emit_stage(run_id, stage, status, progress, message, delay_ms=0):
    if delay_ms:
        time.sleep(delay_ms / 1000.0)
    send({
        "type": "stage",
        "run_id": run_id,
        "stage": stage,
        "status": status,
        "progress": progress,
        "message": message,
    })


STAGES = ("detection", "camera", "feature_extract", "generation", "glb_export")


def emit_success_stages(run_id, behavior, glb_bytes=None):
    stage_delay = int(behavior.get("stage_delay_ms", 0))
    first_delay = int(behavior.get("delay_ms", 0))
    if first_delay:
        time.sleep(first_delay / 1000.0)
    labels = {
        "detection": ("Starting bbox extraction", "Bbox done"),
        "camera": ("Preparing camera", "camera ready"),
        "feature_extract": ("Starting SAM extraction", "SAM done"),
        "generation": ("Starting generation", "Generation complete"),
        "glb_export": ("Exporting GLB", "GLB written"),
    }
    for index, stage in enumerate(STAGES):
        start_msg, done_msg = labels[stage]
        if stage == "glb_export" and glb_bytes is not None:
            done_msg = f"GLB written ({len(glb_bytes)} bytes)"
        emit_stage(run_id, stage, "running", 0, start_msg)
        if stage == "feature_extract":
            emit_stage(run_id, stage, "running", 60, "SAM: 3/5 frames")
        if stage == "generation":
            emit_stage(run_id, stage, "running", 50, "ODE sampling done, exporting")
        if stage_delay and index < len(STAGES) - 1:
            time.sleep(stage_delay / 1000.0)
        emit_stage(run_id, stage, "completed", 100, done_msg)


class FakeWorker:
    def __init__(self):
        self.loaded = False
        self.startup = load_behavior()
        self.behavior = self.startup
        self.bad_line_sent = False

    def run(self):
        while True:
            line = sys.stdin.readline()
            if line == "":
                return 0
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                send({"type": "error", "cmd_id": None, "run_id": None,
                      "code": "invalid_message", "message": "Invalid JSON", "fatal": False})
                continue
            if not isinstance(msg, dict):
                send({"type": "error", "cmd_id": None, "run_id": None,
                      "code": "invalid_message", "message": "Message must be an object", "fatal": False})
                continue
            kind = msg.get("type")
            cmd_id = msg.get("cmd_id")
            if kind == "load":
                self.handle_load(cmd_id)
            elif kind == "run":
                if not self.loaded:
                    send({"type": "error", "cmd_id": cmd_id, "run_id": None,
                          "code": "engine_not_loaded", "message": "Engine is not loaded", "fatal": False})
                    continue
                outcome = self.handle_run(msg)
                if outcome is not None:
                    return outcome
            elif kind == "cancel":
                send({"type": "error", "cmd_id": cmd_id, "run_id": msg.get("run_id"),
                      "code": "unknown_run", "message": "No matching active run", "fatal": False})
            elif kind == "ping":
                if self.behavior.get("mode") == "ignore_ping":
                    continue
                send({"type": "pong", "cmd_id": cmd_id})
            elif kind == "shutdown":
                if self.behavior.get("mode") in ("ignore_shutdown", "deaf_shutdown"):
                    continue
                return 0
            else:
                send({"type": "error", "cmd_id": cmd_id, "run_id": None,
                      "code": "invalid_message", "message": f"Unknown command type: {kind}", "fatal": False})

    def handle_load(self, cmd_id):
        behavior = load_behavior()
        self.behavior = behavior
        pid_record = behavior.get("record_load_pid")
        if pid_record:
            with open(os.path.join(os.getcwd(), pid_record), "a", encoding="utf-8") as handle:
                handle.write(f"{os.getpid()}\n")
        mode = behavior.get("mode", "success")
        delay = int(behavior.get("ready_delay_ms", 0))
        if delay:
            time.sleep(delay / 1000.0)
        if mode == "check_env":
            expected_engine = os.path.join(os.getcwd(), "engine")
            expected_output = os.path.join(os.getcwd(), "output")
            if os.environ.get("MOCAP_ENGINE_ROOT") != expected_engine or os.environ.get("MOCAP_OUTPUT_DIR") != expected_output:
                send({"type": "error", "cmd_id": cmd_id, "run_id": None,
                      "code": "internal_error",
                      "message": f"unexpected env: engine={os.environ.get('MOCAP_ENGINE_ROOT')} output={os.environ.get('MOCAP_OUTPUT_DIR')}",
                      "fatal": True})
                return
        if mode == "engine_load_failed" and not self.loaded:
            send({"type": "error", "cmd_id": cmd_id, "run_id": None,
                  "code": "engine_load_failed", "message": "Engine load failed: missing weights",
                  "fatal": False})
            return
        if mode == "wrong_protocol_version":
            send({
                "type": "ready",
                "protocol_version": 2,
                "cmd_id": cmd_id,
                "worker_version": "0.1.0",
                "engine": {
                    "camera_backend": "static",
                    "detector": "yolo26m",
                    "device": "cuda",
                },
            })
            return
        if mode == "engine_load_failed" and self.loaded:
            self.loaded = True
        else:
            self.loaded = True
        engine = behavior.get("engine") or {
            "camera_backend": "static",
            "detector": "yolo26m",
            "device": "cuda",
        }
        send({
            "type": "ready",
            "cmd_id": cmd_id,
            "worker_version": behavior.get("worker_version", "0.1.0"),
            "engine": engine,
        })
        if mode == "bad_line" and not self.bad_line_sent:
            self.bad_line_sent = True
            sys.stdout.write("this is not-json-line from worker\n")
            sys.stdout.flush()

    def handle_run(self, msg):
        run_id = msg.get("run_id")
        output_dir = msg.get("output_dir")
        behavior = load_behavior()
        self.behavior = behavior
        mode = behavior.get("mode", "success")
        started = time.monotonic()
        if mode in ("success", "check_env"):
            glb = make_glb(run_id)
            npz = make_npz(run_id)
            emit_success_stages(run_id, behavior, glb_bytes=glb)
            write_atomic(os.path.join(output_dir, "motion.npz"), npz)
            write_atomic(os.path.join(output_dir, "motion.glb"), glb)
            self.write_log(run_id, output_dir, "end status=succeeded", started)
            self.send_done_succeeded(run_id, len(glb), sha256_bytes(glb), len(npz), sha256_bytes(npz), started)
            return None
        if mode == "duplicate_stages":
            glb = make_glb(run_id)
            npz = make_npz(run_id)
            emit_stage(run_id, "detection", "running", 0, "Starting bbox extraction")
            emit_stage(run_id, "detection", "completed", 100, "Bbox done")
            emit_stage(run_id, "detection", "running", 40, "Duplicate detection replay")
            emit_stage(run_id, "camera", "running", 0, "Preparing camera")
            emit_stage(run_id, "camera", "completed", 100, "camera ready")
            emit_stage(run_id, "camera", "running", 25, "Duplicate camera replay")
            emit_stage(run_id, "detection", "completed", 100, "Late detection event")
            emit_stage(run_id, "feature_extract", "running", 0, "Starting SAM extraction")
            emit_stage(run_id, "feature_extract", "completed", 100, "SAM done")
            emit_stage(run_id, "generation", "running", 0, "Starting generation")
            emit_stage(run_id, "generation", "completed", 100, "Generation complete")
            emit_stage(run_id, "glb_export", "running", 0, "Exporting GLB")
            emit_stage(run_id, "glb_export", "completed", 100, f"GLB written ({len(glb)} bytes)")
            write_atomic(os.path.join(output_dir, "motion.npz"), npz)
            write_atomic(os.path.join(output_dir, "motion.glb"), glb)
            self.write_log(run_id, output_dir, "end status=succeeded", started)
            self.send_done_succeeded(run_id, len(glb), sha256_bytes(glb), len(npz), sha256_bytes(npz), started)
            return None
        if mode == "failed":
            emit_stage(run_id, "detection", "running", 0, "Starting bbox extraction")
            emit_stage(run_id, "detection", "completed", 100, "Bbox done")
            emit_stage(run_id, "camera", "running", 0, "Preparing camera")
            emit_stage(run_id, "camera", "completed", 100, "camera ready")
            emit_stage(run_id, "feature_extract", "running", 0, "Starting SAM extraction")
            emit_stage(run_id, "feature_extract", "completed", 100, "SAM done")
            emit_stage(run_id, "generation", "running", 0, "Starting generation")
            emit_stage(run_id, "generation", "running", 50, "ODE sampling done, exporting")
            self.write_log(run_id, output_dir, "end status=failed", started)
            send({
                "type": "done",
                "cmd_id": msg.get("cmd_id"),
                "run_id": run_id,
                "status": "failed",
                "error": {"code": "inference_failed", "message": "RuntimeError: CUDA out of memory"},
                "num_frames": None,
                "fps": None,
                "duration_ms": max(1, int((time.monotonic() - started) * 1000)),
                "artifacts": None,
            })
            return None
        if mode == "crash":
            emit_stage(run_id, "detection", "running", 0, "Starting bbox extraction")
            time.sleep(0.05)
            os._exit(7)
        if mode == "out_of_order":
            emit_stage(run_id, "camera", "running", 0, "Preparing camera")
            self.wait_loop(msg, cancel_response=False)
            return 0
        if mode == "bad_line":
            glb = make_glb(run_id)
            npz = make_npz(run_id)
            emit_success_stages(run_id, behavior, glb_bytes=glb)
            write_atomic(os.path.join(output_dir, "motion.npz"), npz)
            write_atomic(os.path.join(output_dir, "motion.glb"), glb)
            self.send_done_succeeded(run_id, len(glb), sha256_bytes(glb), len(npz), sha256_bytes(npz), started)
            return None
        if mode == "missing_glb":
            glb = make_glb(run_id)
            npz = make_npz(run_id)
            emit_success_stages(run_id, behavior, glb_bytes=glb)
            write_atomic(os.path.join(output_dir, "motion.npz"), npz)
            self.send_done_succeeded(run_id, len(glb) + 100, "0" * 64, len(npz), sha256_bytes(npz), started)
            return None
        if mode == "bad_sha":
            glb = make_glb(run_id)
            npz = make_npz(run_id)
            emit_success_stages(run_id, behavior, glb_bytes=glb)
            write_atomic(os.path.join(output_dir, "motion.npz"), npz)
            write_atomic(os.path.join(output_dir, "motion.glb"), glb)
            self.send_done_succeeded(run_id, len(glb), "f" * 64, len(npz), sha256_bytes(npz), started)
            return None
        if mode == "wait_cancel":
            emit_stage(run_id, "detection", "running", 0, "Starting bbox extraction")
            self.wait_loop(msg, cancel_response=True)
            return None
        if mode == "ignore_cancel":
            emit_stage(run_id, "detection", "running", 0, "Starting bbox extraction")
            self.wait_loop(msg, cancel_response=False)
            return None
        if mode == "no_stage":
            self.wait_loop(msg, cancel_response=False)
            return None
        if mode == "slow_run":
            time.sleep(int(behavior.get("run_delay_ms", 500)) / 1000.0)
            glb = make_glb(run_id)
            npz = make_npz(run_id)
            emit_success_stages(run_id, behavior, glb_bytes=glb)
            write_atomic(os.path.join(output_dir, "motion.npz"), npz)
            write_atomic(os.path.join(output_dir, "motion.glb"), glb)
            self.send_done_succeeded(run_id, len(glb), sha256_bytes(glb), len(npz), sha256_bytes(npz), started)
            return None
        raise RuntimeError(f"unknown fake worker mode {mode}")

    def wait_loop(self, run_msg, cancel_response):
        run_id = run_msg.get("run_id")
        started = time.monotonic()
        while True:
            line = sys.stdin.readline()
            if line == "":
                os._exit(0)
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            kind = msg.get("type")
            cmd_id = msg.get("cmd_id")
            if kind == "ping":
                send({"type": "pong", "cmd_id": cmd_id})
            elif kind == "cancel":
                if cancel_response:
                    send({
                        "type": "done",
                        "cmd_id": run_msg.get("cmd_id"),
                        "run_id": run_id,
                        "status": "cancelled",
                        "error": None,
                        "num_frames": None,
                        "fps": None,
                        "duration_ms": max(1, int((time.monotonic() - started) * 1000)),
                        "artifacts": None,
                    })
                    return
            elif kind == "shutdown":
                send({
                    "type": "done",
                    "cmd_id": run_msg.get("cmd_id"),
                    "run_id": run_id,
                    "status": "cancelled",
                    "error": None,
                    "num_frames": None,
                    "fps": None,
                    "duration_ms": max(1, int((time.monotonic() - started) * 1000)),
                    "artifacts": None,
                })
                os._exit(0)
            elif kind == "run":
                send({"type": "error", "cmd_id": cmd_id, "run_id": msg.get("run_id"),
                      "code": "run_in_progress", "message": "A run is already in progress",
                      "fatal": False})

    def send_done_succeeded(self, run_id, glb_size, glb_sha, npz_size, npz_sha, started):
        send({
            "type": "done",
            "cmd_id": self.current_cmd_id,
            "run_id": run_id,
            "status": "succeeded",
            "error": None,
            "num_frames": 151,
            "fps": 30,
            "duration_ms": max(1, int((time.monotonic() - started) * 1000)),
            "artifacts": {
                "glb": {"file": "motion.glb", "size_bytes": glb_size, "sha256": glb_sha},
                "npz": {"file": "motion.npz", "size_bytes": npz_size, "sha256": npz_sha},
            },
        })

    def write_log(self, run_id, output_dir, tail, started):
        try:
            with open(os.path.join(output_dir, "log.txt"), "a", encoding="utf-8") as handle:
                handle.write(f"=== run {run_id} start {now_ts()} ===\n")
                handle.write(f"=== run {run_id} {tail} duration_ms={max(1, int((time.monotonic() - started) * 1000))} ===\n")
        except Exception:
            pass


def main():
    startup = load_behavior()
    if startup.get("mode") == "deaf_shutdown":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    worker = FakeWorker()
    original_handle_run = worker.handle_run

    def handle_run_with_cmd(msg):
        worker.current_cmd_id = msg.get("cmd_id")
        return original_handle_run(msg)

    worker.handle_run = handle_run_with_cmd
    sys.exit(worker.run())


if __name__ == "__main__":
    main()
