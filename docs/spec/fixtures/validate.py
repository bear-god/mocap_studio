#!/usr/bin/env python3
"""Validate docs/spec/fixtures against docs/spec/v1-contracts.md.

Stdlib only. Run from anywhere:

    python3 docs/spec/fixtures/validate.py

Exits 0 and prints OK when every fixture satisfies the contract's structural
invariants (enums, required fields, progress arithmetic, cross-file consistency).
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from math import floor

HERE = Path(__file__).resolve().parent

# ---------------------------------------------------------------- contract facts
STAGES = ["detection", "camera", "feature_extract", "generation", "glb_export"]
STAGE_LABELS = {"detection", "camera", "feature_extract", "generation", "glb_export"}
RUN_STATUSES = {"queued", "running", "succeeded", "failed", "cancelled"}
TERMINAL = {"succeeded", "failed", "cancelled"}
STAGE_STATUSES = {"pending", "running", "completed", "failed", "cancelled"}
PROTOCOL_TYPES = {"load", "run", "cancel", "shutdown", "ping",
                  "ready", "stage", "done", "error", "pong"}
COMMAND_TYPES = {"load", "run", "cancel", "shutdown", "ping"}
CAMERA_BACKENDS = {"pi4", "vggt", "simplevo", "static"}
DEVICES = {"cuda", "cpu"}
HTTP_ERROR_CODES = {
    "invalid_request", "missing_video", "empty_video", "invalid_query",
    "unsupported_media_type", "payload_too_large", "not_found", "run_active",
    "run_not_active", "artifact_not_ready", "artifact_not_available",
    "artifact_missing", "worker_unavailable", "internal_error",
}
RUN_ERROR_CODES = {
    "server_restarted", "worker_crashed", "worker_protocol_error", "worker_timeout",
    "inference_failed", "invalid_input", "body_model_missing", "body_model_invalid",
    "unsupported_joint_count", "motion_invalid", "motion_missing",
    "skin_weights_invalid", "write_failed", "glb_export_failed", "internal_error",
}
PROTOCOL_ERROR_CODES = {
    "invalid_message", "unsupported_protocol_version", "engine_not_loaded",
    "engine_load_failed", "run_in_progress", "invalid_params", "unknown_run",
    "internal_error",
}
PARAMS = {
    "seed": 0, "cfg_scale": 1.0, "steps": 20, "max_frames": 900,
    "detector": "yolo26m", "camera": "auto", "person_selection": "auto",
}
ARTIFACT_FILES = {"glb": "motion.glb", "npz": "motion.npz"}

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
UUID4_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
STEM_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
CMD_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
INPUT_FILE_RE = re.compile(r"^input\.(mp4|mov)$")

ERRORS: list[str] = []
CHECKS = 0


def check(cond: bool, where: str, msg: str) -> None:
    global CHECKS
    CHECKS += 1
    if not cond:
        ERRORS.append(f"{where}: {msg}")


def is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def load(name: str) -> dict:
    path = HERE / name
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - report every fixture failure
        ERRORS.append(f"{name}: cannot load JSON: {exc}")
        return {}


def check_ts(value, where: str, nullable: bool = False) -> None:
    if value is None:
        check(nullable, where, "timestamp must not be null")
        return
    ok = isinstance(value, str) and bool(TS_RE.match(value))
    if ok:
        try:
            datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
        except ValueError:
            ok = False
    check(ok, where, f"invalid timestamp {value!r}")


def check_uuid(value, where: str) -> None:
    check(isinstance(value, str) and bool(UUID4_RE.match(value)), where,
          f"not a lowercase UUID v4: {value!r}")


def check_error_body(err, where: str, allowed: set[str]) -> None:
    check(isinstance(err, dict), where, "error must be an object")
    if not isinstance(err, dict):
        return
    check(set(err) == {"code", "message"}, where, f"error keys must be exactly code/message, got {sorted(err)}")
    code = err.get("code")
    check(code in allowed, where, f"unknown error code {code!r}")
    msg = err.get("message")
    check(isinstance(msg, str) and 0 < len(msg) <= 500 and "\n" not in msg,
          where, "error message must be a single-line string <= 500 chars")


def check_artifacts(artifacts, where: str) -> None:
    check(isinstance(artifacts, dict), where, "artifacts must be an object")
    if not isinstance(artifacts, dict):
        return
    check(set(artifacts) == {"glb", "npz"}, where, "artifacts must have exactly glb/npz")
    for kind in ("glb", "npz"):
        item = artifacts.get(kind)
        check(isinstance(item, dict), f"{where}.{kind}", "must be an object")
        if not isinstance(item, dict):
            continue
        check(set(item) == {"available", "size_bytes", "sha256"}, f"{where}.{kind}",
              "keys must be exactly available/size_bytes/sha256")
        available = item.get("available")
        check(isinstance(available, bool), f"{where}.{kind}", "available must be bool")
        if available:
            check(is_int(item.get("size_bytes")) and item["size_bytes"] > 0,
                  f"{where}.{kind}", "available artifact needs positive size_bytes")
            check(isinstance(item.get("sha256"), str) and bool(HEX64_RE.match(item["sha256"])),
                  f"{where}.{kind}", "available artifact needs 64-hex sha256")
        else:
            check(item.get("size_bytes") is None, f"{where}.{kind}", "unavailable size_bytes must be null")
            check(item.get("sha256") is None, f"{where}.{kind}", "unavailable sha256 must be null")


def check_stage(stage, where: str) -> None:
    check(isinstance(stage, dict), where, "stage must be an object")
    if not isinstance(stage, dict):
        return
    required = {"name", "status", "progress", "message", "started_at", "finished_at"}
    check(required <= set(stage), where, f"stage missing keys {sorted(required - set(stage))}")
    check(stage.get("name") in STAGE_LABELS, where, f"bad stage name {stage.get('name')!r}")
    status = stage.get("status")
    check(status in STAGE_STATUSES, where, f"bad stage status {status!r}")
    progress = stage.get("progress")
    check(is_int(progress) and 0 <= progress <= 100, where, "stage progress must be int 0..100")
    message = stage.get("message")
    check(isinstance(message, str) and "\n" not in message and len(message) <= 500,
          where, "stage message must be a single-line string <= 500 chars")
    check_ts(stage.get("started_at"), f"{where}.started_at", nullable=True)
    check_ts(stage.get("finished_at"), f"{where}.finished_at", nullable=True)

    if status == "pending":
        check(progress == 0, where, "pending stage must have progress 0")
        check(stage.get("started_at") is None and stage.get("finished_at") is None,
              where, "pending stage must have null timestamps")
    elif status == "running":
        check(is_int(progress) and 0 <= progress < 100, where, "running stage must have 0 <= progress < 100")
        check(stage.get("started_at") is not None, where, "running stage needs started_at")
        check(stage.get("finished_at") is None, where, "running stage must not have finished_at")
    elif status == "completed":
        check(progress == 100, where, "completed stage must have progress 100")
        check(stage.get("started_at") is not None and stage.get("finished_at") is not None,
              where, "completed stage needs both timestamps")
    else:  # failed / cancelled
        check(is_int(progress) and 0 <= progress <= 100, where, "terminal stage needs progress 0..100")
        check(stage.get("started_at") is not None and stage.get("finished_at") is not None,
              where, f"{status} stage needs both timestamps")

    if stage.get("started_at") and stage.get("finished_at"):
        check(stage["started_at"] <= stage["finished_at"], where, "started_at must not be after finished_at")


def check_run(run, where: str, detail: bool) -> None:
    check(isinstance(run, dict), where, "run must be an object")
    if not isinstance(run, dict):
        return
    required = {
        "id", "filename", "video_stem", "status", "stage", "progress",
        "cancel_requested", "error", "created_at", "started_at", "finished_at",
        "num_frames", "fps", "duration_ms", "camera_backend", "artifacts",
    }
    check(required <= set(run), where, f"run missing keys {sorted(required - set(run))}")

    check_uuid(run.get("id"), f"{where}.id")
    check(isinstance(run.get("filename"), str) and run["filename"], where, "filename must be a non-empty string")
    check(isinstance(run.get("video_stem"), str) and bool(STEM_RE.match(run["video_stem"])),
          f"{where}.video_stem", "video_stem must match [A-Za-z0-9._-]{1,80}")

    status = run.get("status")
    check(status in RUN_STATUSES, where, f"bad run status {status!r}")
    stage = run.get("stage")
    check(stage is None or stage in STAGE_LABELS, where, f"bad run stage {stage!r}")
    progress = run.get("progress")
    check(is_int(progress) and 0 <= progress <= 100, where, "progress must be int 0..100")
    check(isinstance(run.get("cancel_requested"), bool), where, "cancel_requested must be bool")
    check_ts(run.get("created_at"), f"{where}.created_at")
    check_ts(run.get("started_at"), f"{where}.started_at", nullable=True)
    check_ts(run.get("finished_at"), f"{where}.finished_at", nullable=True)
    num_frames = run.get("num_frames")
    check(num_frames is None or (is_int(num_frames) and num_frames > 0),
          where, "num_frames must be null or positive int")
    check(run.get("fps") == 30, where, "fps must be 30")
    duration = run.get("duration_ms")
    check(duration is None or (is_int(duration) and duration >= 0),
          where, "duration_ms must be null or non-negative int")
    backend = run.get("camera_backend")
    check(backend is None or backend in CAMERA_BACKENDS, where, f"bad camera_backend {backend!r}")
    check_artifacts(run.get("artifacts"), f"{where}.artifacts")

    err = run.get("error")
    if status == "failed":
        check_error_body(err, f"{where}.error", RUN_ERROR_CODES)
    else:
        check(err is None, where, f"status={status} must have error=null")

    if status == "queued":
        check(run.get("started_at") is None, where, "queued run must have null started_at")
        check(progress == 0, where, "queued run must have progress 0")
        check(stage is None, where, "queued run must have stage=null")
    if status in TERMINAL:
        check(run.get("finished_at") is not None, where, "terminal run needs finished_at")
    if status == "succeeded":
        check(all(run["artifacts"][k]["available"] for k in ("glb", "npz")),
              where, "succeeded run needs both artifacts")
        check(is_int(num_frames) and num_frames > 0, where, "succeeded run needs num_frames")
        check(is_int(duration) and duration >= 0, where, "succeeded run needs duration_ms")
        check(stage == "glb_export", where, "succeeded run stage must be glb_export")
        check(progress == 100, where, "succeeded run progress must be 100")

    if not detail:
        return

    check(run.get("params") == PARAMS, f"{where}.params", f"params must equal fixed params {PARAMS}")
    stages = run.get("stages")
    check(isinstance(stages, list) and len(stages) == 5, where, "detail must have exactly 5 stages")
    if not (isinstance(stages, list) and len(stages) == 5):
        return
    for index, stage_obj in enumerate(stages):
        check_stage(stage_obj, f"{where}.stages[{index}]")
        check(stage_obj.get("name") == STAGES[index], f"{where}.stages[{index}]",
              f"stage name must be {STAGES[index]!r}, got {stage_obj.get('name')!r}")

    # sequence: completed prefix, at most one active terminal, pending suffix
    first_open = next((i for i, s in enumerate(stages) if s.get("status") != "completed"), None)
    if first_open is None:
        check(status == "succeeded", where, "all stages completed but run is not succeeded")
    else:
        for i in range(first_open):
            check(stages[i].get("status") == "completed", where, "stage order/status prefix invalid")
        active = [s for s in stages[first_open:] if s.get("status") in ("running", "failed", "cancelled")]
        check(len(active) <= 1, where, "at most one stage may be running/failed/cancelled")
        if status in {"running", "failed"}:
            check(len(active) == 1, where, f"{status} run needs exactly one active stage")
        if status == "cancelled":
            check(len(active) <= 1, where, "cancelled run has too many active stages")
        for i in range(first_open + 1, 5):
            check(stages[i].get("status") == "pending", where, "stages after the active one must be pending")
        if active:
            check(active[0] is stages[first_open], where, "active stage must be the first non-completed stage")

    # overall progress = floor(sum(stage progress) / 5)
    expected = 100 if status == "succeeded" else floor(sum(s.get("progress", 0) for s in stages) / 5)
    check(progress == expected, where, f"progress {progress} != floor(sum/5) == {expected}")

    # run.stage = current/last executed stage
    running = [s["name"] for s in stages if s.get("status") == "running"]
    stopped = [s["name"] for s in stages if s.get("status") in ("failed", "cancelled")]
    if running:
        check(stage == running[0], where, f"run.stage must be {running[0]!r} while running")
    elif stopped:
        check(stage == stopped[0], where, f"run.stage must be {stopped[0]!r} after {status}")
    elif all(s.get("status") == "completed" for s in stages):
        check(stage == STAGES[-1], where, "completed run stage must be glb_export")
    else:
        check(stage is None, where, "run.stage must be null before any stage")


def check_run_list(doc: dict) -> None:
    where = "run-list.json"
    check(set(doc) == {"runs", "total", "limit", "offset"}, where,
          "list keys must be exactly runs/total/limit/offset")
    runs = doc.get("runs")
    check(isinstance(runs, list), where, "runs must be a list")
    if not isinstance(runs, list):
        return
    check(doc.get("total") == len(runs), where, "total must equal len(runs)")
    check(is_int(doc.get("limit")) and 1 <= doc["limit"] <= 200, where, "limit must be int 1..200")
    check(is_int(doc.get("offset")) and doc["offset"] >= 0, where, "offset must be non-negative int")
    for i, run in enumerate(runs):
        check_run(run, f"{where}.runs[{i}]", detail=False)
    created = [r.get("created_at") for r in runs]
    check(created == sorted(created, reverse=True), where, "runs must be sorted by created_at DESC")


def check_health(doc: dict) -> None:
    where = "health"
    required = {"status", "version", "uptime_s", "worker", "queue"}
    check(required <= set(doc), where, f"health missing {sorted(required - set(doc))}")
    check(doc.get("status") in {"ok", "degraded"}, where, "status must be ok/degraded")
    check(isinstance(doc.get("version"), str), where, "version must be a string")
    check(is_int(doc.get("uptime_s")) and doc["uptime_s"] >= 0, where, "uptime_s must be non-negative int")
    worker = doc.get("worker")
    check(isinstance(worker, dict), where, "worker must be an object")
    if isinstance(worker, dict):
        state = worker.get("state")
        check(state in {"starting", "ready", "unavailable"}, where, f"bad worker state {state!r}")
        check(worker.get("protocol_version") in (None, 1), where, "protocol_version must be null or 1")
        check(worker.get("worker_version") is None or isinstance(worker.get("worker_version"), str),
              where, "worker_version must be null or string")
        backend = worker.get("camera_backend")
        check(backend is None or backend in CAMERA_BACKENDS, where, f"bad camera_backend {backend!r}")
        check(worker.get("detector") is None or isinstance(worker.get("detector"), str),
              where, "detector must be null or string")
        check(worker.get("device") in (None, "cuda", "cpu"), where, "device must be null/cuda/cpu")
        check(is_int(worker.get("restarts")) and worker["restarts"] >= 0, where, "restarts must be non-negative int")
        last = worker.get("last_error")
        if last is not None:
            check_error_body(last, f"{where}.worker.last_error",
                             RUN_ERROR_CODES | PROTOCOL_ERROR_CODES | {"worker_config_missing"})
        check((doc.get("status") == "ok") == (state == "ready"), where,
              "status ok iff worker.state == ready")
    queue = doc.get("queue")
    check(isinstance(queue, dict) and set(queue) == {"queued", "running"}, where,
          "queue must have exactly queued/running")
    if isinstance(queue, dict):
        check(is_int(queue.get("queued")) and queue["queued"] >= 0, where, "queue.queued must be non-negative int")
        running = queue.get("running")
        if running is not None:
            check_uuid(running, f"{where}.queue.running")


def check_meta(doc: dict) -> None:
    where = "run-meta.json"
    required = {
        "run_id", "filename", "video_stem", "input", "status", "stage", "progress",
        "created_at", "started_at", "finished_at", "params", "engine", "result", "error",
    }
    check(required <= set(doc), where, f"meta missing {sorted(required - set(doc))}")
    check_uuid(doc.get("run_id"), f"{where}.run_id")
    check(isinstance(doc.get("filename"), str) and doc["filename"], where, "filename must be non-empty string")
    check(isinstance(doc.get("video_stem"), str) and bool(STEM_RE.match(doc["video_stem"])),
          f"{where}.video_stem", "bad video_stem")
    check(doc.get("status") in RUN_STATUSES, where, "bad status")
    check(doc.get("params") == PARAMS, f"{where}.params", "params must equal fixed params")
    check_ts(doc.get("created_at"), f"{where}.created_at")
    check_ts(doc.get("started_at"), f"{where}.started_at", nullable=True)
    check_ts(doc.get("finished_at"), f"{where}.finished_at", nullable=True)

    inp = doc.get("input")
    check(isinstance(inp, dict) and set(inp) == {"file", "size_bytes", "sha256"}, where,
          "input must have exactly file/size_bytes/sha256")
    if isinstance(inp, dict):
        check(isinstance(inp.get("file"), str) and bool(INPUT_FILE_RE.match(inp["file"])),
              f"{where}.input.file", "input file must be input.mp4/input.mov")
        check(is_int(inp.get("size_bytes")) and inp["size_bytes"] > 0,
              f"{where}.input.size_bytes", "input size must be positive")
        check(isinstance(inp.get("sha256"), str) and bool(HEX64_RE.match(inp["sha256"])),
              f"{where}.input.sha256", "input sha256 must be 64 hex")

    engine = doc.get("engine")
    check(isinstance(engine, dict) and {"camera_backend", "detector", "worker_version"} <= set(engine),
          where, "engine must have camera_backend/detector/worker_version")
    if isinstance(engine, dict):
        check(engine.get("camera_backend") in CAMERA_BACKENDS, where, "bad engine.camera_backend")
        check(isinstance(engine.get("detector"), str), where, "engine.detector must be string")
        check(isinstance(engine.get("worker_version"), str), where, "engine.worker_version must be string")

    result = doc.get("result")
    if doc.get("status") == "succeeded":
        check(isinstance(result, dict), where, "succeeded meta needs result")
        if isinstance(result, dict):
            check(is_int(result.get("num_frames")) and result["num_frames"] > 0,
                  f"{where}.result.num_frames", "num_frames must be positive")
            check(result.get("fps") == 30, f"{where}.result.fps", "fps must be 30")
            check(is_int(result.get("duration_ms")) and result["duration_ms"] >= 0,
                  f"{where}.result.duration_ms", "duration_ms must be non-negative")
            arts = result.get("artifacts")
            check(isinstance(arts, dict) and set(arts) == {"glb", "npz"},
                  f"{where}.result.artifacts", "artifacts must have glb/npz")
            if isinstance(arts, dict):
                for kind in ("glb", "npz"):
                    item = arts.get(kind)
                    check(isinstance(item, dict), f"{where}.result.artifacts.{kind}", "must be object")
                    if isinstance(item, dict):
                        check(item.get("file") == ARTIFACT_FILES[kind],
                              f"{where}.result.artifacts.{kind}.file",
                              f"file must be {ARTIFACT_FILES[kind]!r}")
                        check(is_int(item.get("size_bytes")) and item["size_bytes"] > 0,
                              f"{where}.result.artifacts.{kind}.size_bytes", "size must be positive")
                        check(isinstance(item.get("sha256"), str) and bool(HEX64_RE.match(item["sha256"])),
                              f"{where}.result.artifacts.{kind}.sha256", "sha256 must be 64 hex")
        check(doc.get("error") is None, where, "succeeded meta must have error=null")
    else:
        check(result is None, where, "non-succeeded meta must have result=null")
        if doc.get("status") == "failed":
            check_error_body(doc.get("error"), f"{where}.error", RUN_ERROR_CODES)
        else:
            check(doc.get("error") is None, where, "non-failed meta must have error=null")


def check_protocol_message(msg, where: str) -> None:
    check(isinstance(msg, dict), where, "message must be an object")
    if not isinstance(msg, dict):
        return
    check(msg.get("protocol_version") == 1, where, "protocol_version must be 1")
    kind = msg.get("type")
    check(kind in PROTOCOL_TYPES, where, f"unknown message type {kind!r}")

    if kind in COMMAND_TYPES:
        check(isinstance(msg.get("cmd_id"), str) and bool(CMD_ID_RE.match(msg["cmd_id"])),
              where, "command needs cmd_id matching [A-Za-z0-9._-]{1,64}")
    elif "cmd_id" in msg and msg["cmd_id"] is not None:
        check(bool(CMD_ID_RE.match(msg["cmd_id"])), where, "bad cmd_id")

    if kind in {"ready", "stage", "done", "error", "pong"}:
        check_ts(msg.get("timestamp"), f"{where}.timestamp")

    if kind == "load":
        check("run_id" not in msg, where, "load must not carry run_id")
    elif kind == "run":
        check_uuid(msg.get("run_id"), f"{where}.run_id")
        check(isinstance(msg.get("video_path"), str) and msg["video_path"].startswith("/"),
              where, "video_path must be absolute")
        check(isinstance(msg.get("output_dir"), str) and msg["output_dir"].startswith("/"),
              where, "output_dir must be absolute")
        check(msg.get("params") == PARAMS, where, f"params must equal {PARAMS}")
    elif kind == "cancel":
        check_uuid(msg.get("run_id"), f"{where}.run_id")
    elif kind == "ready":
        check(isinstance(msg.get("worker_version"), str), where, "worker_version required")
        engine = msg.get("engine")
        check(isinstance(engine, dict) and set(engine) == {"camera_backend", "detector", "device"},
              where, "engine must have exactly camera_backend/detector/device")
        if isinstance(engine, dict):
            check(engine.get("camera_backend") in CAMERA_BACKENDS, where, "bad camera_backend")
            check(isinstance(engine.get("detector"), str), where, "bad detector")
            check(engine.get("device") in DEVICES, where, "bad device")
    elif kind == "stage":
        check_uuid(msg.get("run_id"), f"{where}.run_id")
        check(msg.get("stage") in STAGE_LABELS, where, f"bad stage {msg.get('stage')!r}")
        check(msg.get("status") in {"running", "completed"}, where, "stage event status must be running/completed")
        progress = msg.get("progress")
        check(is_int(progress) and 0 <= progress <= 100, where, "progress must be int 0..100")
        message = msg.get("message")
        check(isinstance(message, str) and "\n" not in message and len(message) <= 500,
              where, "message must be single-line <= 500 chars")
        if msg.get("status") == "completed":
            check(progress == 100, where, "completed stage event needs progress 100")
        else:
            check(is_int(progress) and 0 <= progress < 100, where, "running stage event needs 0 <= progress < 100")
    elif kind == "done":
        check_uuid(msg.get("run_id"), f"{where}.run_id")
        status = msg.get("status")
        check(status in TERMINAL, where, f"done status must be terminal, got {status!r}")
        duration = msg.get("duration_ms")
        check(is_int(duration) and duration >= 0, where, "duration_ms must be non-negative int")
        arts = msg.get("artifacts")
        if status == "succeeded":
            check(msg.get("error") is None, where, "succeeded done needs error=null")
            check(isinstance(arts, dict) and set(arts) == {"glb", "npz"},
                  where, "succeeded done needs glb+npz artifacts")
            if isinstance(arts, dict):
                for kind in ("glb", "npz"):
                    item = arts.get(kind)
                    check(isinstance(item, dict), f"{where}.artifacts.{kind}", "must be object")
                    if isinstance(item, dict):
                        check(item.get("file") == ARTIFACT_FILES[kind],
                              f"{where}.artifacts.{kind}.file", f"file must be {ARTIFACT_FILES[kind]!r}")
                        check(is_int(item.get("size_bytes")) and item["size_bytes"] > 0,
                              f"{where}.artifacts.{kind}.size_bytes", "size must be positive")
                        check(isinstance(item.get("sha256"), str) and bool(HEX64_RE.match(item["sha256"])),
                              f"{where}.artifacts.{kind}.sha256", "sha256 must be 64 hex")
            check(is_int(msg.get("num_frames")) and msg["num_frames"] > 0,
                  where, "succeeded done needs num_frames")
            check(msg.get("fps") == 30, where, "succeeded done needs fps=30")
        elif status == "failed":
            check_error_body(msg.get("error"), f"{where}.error", RUN_ERROR_CODES)
            check(arts is None, where, "failed done must have artifacts=null")
        else:  # cancelled
            check(msg.get("error") is None, where, "cancelled done needs error=null")
            check(arts is None, where, "cancelled done must have artifacts=null")
    elif kind == "error":
        check(msg.get("code") in PROTOCOL_ERROR_CODES, where, f"bad protocol error code {msg.get('code')!r}")
        check(isinstance(msg.get("fatal"), bool), where, "fatal must be bool")
        message = msg.get("message")
        check(isinstance(message, str) and 0 < len(message) <= 500 and "\n" not in message,
              where, "error message must be single-line <= 500 chars")
        run_id = msg.get("run_id")
        if run_id is not None:
            check_uuid(run_id, f"{where}.run_id")
    elif kind == "pong":
        check(isinstance(msg.get("cmd_id"), str), where, "pong needs cmd_id")


def check_session(lines: list[dict]) -> None:
    where = "worker-session.jsonl"
    check(len(lines) >= 8, where, "session is too short")
    for i, msg in enumerate(lines):
        check_protocol_message(msg, f"{where}[{i}]")
    types = [m.get("type") for m in lines]
    check(types[:2] == ["load", "ready"], where, "session must start with load → ready")
    if types[2:3] != ["run"]:
        check(False, where, "third message must be run")
        return
    run_id = lines[2].get("run_id")
    run_cmd = lines[2].get("cmd_id")

    seen_done = False
    stage_state: dict[str, str] = {}
    stage_progress: dict[str, int] = {}
    order = [i for i in range(len(lines)) if types[i] == "stage"]
    last_index = -1
    for i in order:
        msg = lines[i]
        stage = msg.get("stage")
        idx = STAGES.index(stage)
        check(idx >= last_index, where, f"stage {stage} out of order")
        last_index = idx
        check(msg.get("run_id") == run_id, where, "stage run_id mismatch")
        if stage not in stage_state:
            check(ok := (msg.get("status") == "running" and msg.get("progress") == 0),
                  where, f"first {stage} event must be running@0")
            stage_progress[stage] = 0
        else:
            check(stage_state[stage] != "completed", where, f"{stage} event after completed")
            check(msg.get("progress") >= stage_progress[stage], where, f"{stage} progress went backwards")
        stage_progress[stage] = msg.get("progress")
        stage_state[stage] = msg.get("status")
        if msg.get("status") == "completed":
            check(idx == last_index, where, "completed stage must be current")
    check(last_index == len(STAGES) - 1, where, "session did not reach glb_export")
    check(all(stage_state.get(name) == "completed" for name in STAGES),
          where, f"not all stages completed: {stage_state}")

    for i, msg in enumerate(lines):
        if types[i] == "done":
            check(not seen_done, where, "multiple done events")
            seen_done = True
            check(msg.get("run_id") == run_id, where, "done run_id mismatch")
            check(msg.get("cmd_id") == run_cmd, where, "done must echo run cmd_id")
            check(msg.get("status") == "succeeded", where, "session done should be succeeded")
            check(i > max(order), where, "done before last stage")
        elif types[i] == "stage":
            check(not seen_done, where, "stage event after done")
        elif seen_done and types[i] not in {"ping", "pong", "shutdown"}:
            check(False, where, f"unexpected {types[i]} after done")
    check(seen_done, where, "session has no done event")

    for i, kind in enumerate(types):
        if kind == "ping":
            check(i + 1 < len(types) and types[i + 1] == "pong", where, "ping must be followed by pong")
            check(lines[i + 1].get("cmd_id") == lines[i].get("cmd_id"), where, "pong cmd_id mismatch")
        if kind == "shutdown":
            check(i == len(types) - 1, where, "shutdown must be the last message")
    check(types[-1] == "shutdown", where, "session must end with shutdown")


def main() -> int:
    files = sorted(p.name for p in HERE.glob("*.json")) + ["worker-session.jsonl"]
    print(f"validating {len(files)} fixtures in {HERE}")

    run_create = load("run-create-response.json")
    run_running = load("run-detail-running.json")
    run_succeeded = load("run-detail-succeeded.json")
    run_failed = load("run-detail-failed.json")
    run_list = load("run-list.json")
    meta = load("run-meta.json")
    health_ready = load("health-ready.json")
    health_degraded = load("health-degraded.json")
    worker_ready = load("worker-ready.json")
    worker_stage = load("worker-stage.json")
    worker_done = load("worker-done.json")
    worker_error = load("worker-error.json")
    session_path = HERE / "worker-session.jsonl"
    session_lines = []
    if session_path.exists():
        for lineno, raw in enumerate(session_path.read_text(encoding="utf-8").splitlines(), 1):
            if not raw.strip():
                ERRORS.append(f"worker-session.jsonl:{lineno}: blank line")
                continue
            try:
                session_lines.append(json.loads(raw))
            except json.JSONDecodeError as exc:
                ERRORS.append(f"worker-session.jsonl:{lineno}: invalid JSON: {exc}")

    check_run(run_create, "run-create-response.json", detail=True)
    check_run(run_running, "run-detail-running.json", detail=True)
    check_run(run_succeeded, "run-detail-succeeded.json", detail=True)
    check_run(run_failed, "run-detail-failed.json", detail=True)
    check_run_list(run_list)
    check_meta(meta)
    check_health(health_ready)
    check_health(health_degraded)
    check_protocol_message(worker_ready, "worker-ready.json")
    check_protocol_message(worker_stage, "worker-stage.json")
    check_protocol_message(worker_done, "worker-done.json")
    check_protocol_message(worker_error, "worker-error.json")
    check_session(session_lines)

    for name in ("error-not-found.json", "error-payload-too-large.json",
                 "error-worker-unavailable.json"):
        check_error_body(load(name), name, HTTP_ERROR_CODES)

    # ------------------------------------------------------- cross-file checks
    check(run_succeeded.get("id") == meta.get("run_id") == worker_done.get("run_id"),
          "cross", "succeeded run / meta / done must share one run_id")
    for kind in ("glb", "npz"):
        a = run_succeeded.get("artifacts", {}).get(kind, {})
        b = meta.get("result", {}).get("artifacts", {}).get(kind, {})
        c = worker_done.get("artifacts", {}).get(kind, {})
        check(a.get("size_bytes") == b.get("size_bytes") == c.get("size_bytes"),
              "cross", f"{kind} size must match across run detail / meta / done")
        check(a.get("sha256") == b.get("sha256") == c.get("sha256"),
              "cross", f"{kind} sha256 must match across run detail / meta / done")
        check(b.get("file") == c.get("file") == ARTIFACT_FILES[kind],
              "cross", f"{kind} file name must match across meta / done")
    check(worker_stage in session_lines, "cross", "worker-stage.json must appear verbatim in session")
    check(worker_done in session_lines, "cross", "worker-done.json must appear verbatim in session")
    check(worker_ready in session_lines, "cross", "worker-ready.json must appear verbatim in session")

    summaries = {r.get("id"): r for r in run_list.get("runs", [])}
    for detail in (run_running, run_succeeded, run_failed):
        summary = summaries.get(detail.get("id"))
        check(summary is not None, "cross", f"list must contain {detail.get('id')}")
        if summary is not None:
            for key in ("filename", "video_stem", "status", "stage", "progress",
                        "created_at", "started_at", "finished_at", "num_frames",
                        "duration_ms", "camera_backend", "artifacts", "error"):
                check(summary.get(key) == detail.get(key), "cross",
                      f"list summary field {key!r} must match detail {detail.get('id')}")

    if ERRORS:
        print(f"\nFAIL: {len(ERRORS)} issue(s) across {CHECKS} checks\n", file=sys.stderr)
        for err in ERRORS:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"OK: {CHECKS} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
