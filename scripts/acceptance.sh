#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

ARTIFACT_DIR="${MOCAP_ACCEPTANCE_DIR:-$REPO_ROOT/output/acceptance}"
ARTIFACT_DIR="$(python3 -c 'import os, sys; print(os.path.abspath(sys.argv[1]))' "$ARTIFACT_DIR")"
case "$ARTIFACT_DIR" in
  "$REPO_ROOT/output/"*) ;;
  *)
    echo "MOCAP_ACCEPTANCE_DIR must be under $REPO_ROOT/output/" >&2
    exit 2
    ;;
esac

VENV_PY="$REPO_ROOT/.venv/bin/python"
ENGINE_PY="$REPO_ROOT/engine/.venv/bin/python"
ENGINE_ROOT="$REPO_ROOT/engine/flowhmr"
EXAMPLE_VIDEO="$ENGINE_ROOT/assets/example/example.mp4"
BODY_MODEL="$ENGINE_ROOT/assets/body_models/smplh/neutral/model.npz"
SERVER_BIN="$REPO_ROOT/server/target/debug/mocap-server"
RUNTIME_DIR="$ARTIFACT_DIR/runtime"
LOG_DIR="$ARTIFACT_DIR/logs"
READY_TIMEOUT="${MOCAP_ACCEPTANCE_READY_TIMEOUT:-420}"
SKIP_UNIT="${MOCAP_ACCEPTANCE_SKIP_UNIT_TESTS:-0}"

rm -rf "$ARTIFACT_DIR"
mkdir -p "$ARTIFACT_DIR" "$LOG_DIR" "$RUNTIME_DIR"

if [ -n "${MOCAP_ACCEPTANCE_PORT:-}" ]; then
  PORT="$MOCAP_ACCEPTANCE_PORT"
else
  PORT="$(python3 - <<'PY'
import socket

sock = socket.socket()
sock.bind(("127.0.0.1", 0))
print(sock.getsockname()[1])
sock.close()
PY
)"
fi

SERVER_PID=""
GPU_PID=""
CLEANUP_DONE=0

stop_server() {
  if [ -n "${SERVER_PID:-}" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
    local children
    children="$(pgrep -P "$SERVER_PID" 2>/dev/null || true)"
    kill -TERM "$SERVER_PID" 2>/dev/null || true
    for _ in $(seq 1 200); do
      kill -0 "$SERVER_PID" 2>/dev/null || break
      sleep 0.1
    done
    for pid in $children; do
      kill -TERM "$pid" 2>/dev/null || true
    done
    sleep 0.3
    if kill -0 "$SERVER_PID" 2>/dev/null; then
      kill -KILL "$SERVER_PID" 2>/dev/null || true
    fi
    for pid in $children; do
      kill -KILL "$pid" 2>/dev/null || true
    done
  fi
  SERVER_PID=""
}

cleanup() {
  local rc=$?
  if [ "$CLEANUP_DONE" = "1" ]; then
    return
  fi
  CLEANUP_DONE=1
  set +e
  if [ -n "${GPU_PID:-}" ] && kill -0 "$GPU_PID" 2>/dev/null; then
    kill "$GPU_PID" 2>/dev/null || true
    wait "$GPU_PID" 2>/dev/null || true
  fi
  stop_server
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

step() {
  echo
  echo "============================================================"
  echo "[acceptance] $*"
  echo "============================================================"
}

run_logged() {
  local log="$1"
  shift
  if ! "$@" >"$log" 2>&1; then
    echo "[acceptance] FAILED: $* (log: $log)"
    tail -n 60 "$log"
    exit 1
  fi
}

step "1/8 Environment readiness and build"

run_logged "$ARTIFACT_DIR/provision-check.txt" python3 scripts/provision.py --check
for required in "$VENV_PY" "$ENGINE_PY" "$EXAMPLE_VIDEO" "$BODY_MODEL"; do
  if [ ! -e "$required" ]; then
    echo "[acceptance] FAILED: missing required path: $required"
    exit 1
  fi
done
for tool in node pnpm cargo blender curl python3; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "[acceptance] FAILED: missing required tool: $tool"
    exit 1
  fi
done

{
  echo "utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "git_commit=$(git rev-parse HEAD)"
  echo "git_branch=$(git rev-parse --abbrev-ref HEAD)"
  echo "host=$(uname -srm)"
  echo "cpu=$(nproc) cores"
  echo "python3=$(python3 --version)"
  echo "test_venv=$("$VENV_PY" --version)"
  echo "engine_python=$("$ENGINE_PY" --version)"
  echo "node=$(node --version)"
  echo "pnpm=$(pnpm --version)"
  echo "cargo=$(cargo --version)"
  echo "rustc=$(rustc --version)"
  echo "blender=$(blender --version | head -n 1)"
  if command -v nvidia-smi >/dev/null 2>&1; then
    echo "gpu=$(nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader -i 0)"
  fi
  echo "engine_path=$(readlink -f "$REPO_ROOT/engine")"
  if [ -L "$REPO_ROOT/engine" ]; then
    echo "engine_symlink=yes"
  else
    echo "engine_symlink=no"
  fi
  echo "engine_du_symlink=$(du -sh "$REPO_ROOT/engine" 2>/dev/null | awk '{print $1}')"
  echo "engine_disk_follow=$(du -shL "$REPO_ROOT/engine" 2>/dev/null | awk '{print $1}')"
} >"$ARTIFACT_DIR/environment.txt"

if [ -d "$REPO_ROOT/web/node_modules" ]; then
  run_logged "$LOG_DIR/pnpm-install.log" bash -c \
    "cd '$REPO_ROOT/web' && (pnpm install --offline --frozen-lockfile || pnpm install --frozen-lockfile)"
else
  run_logged "$LOG_DIR/pnpm-install.log" bash -c \
    "cd '$REPO_ROOT/web' && pnpm install --frozen-lockfile"
fi
run_logged "$LOG_DIR/web-build.log" bash -c "cd '$REPO_ROOT/web' && pnpm build"
if [ ! -f "$REPO_ROOT/web/dist/index.html" ]; then
  echo "[acceptance] FAILED: web/dist/index.html was not produced"
  exit 1
fi

run_logged "$LOG_DIR/cargo-build.log" bash -c "cd '$REPO_ROOT/server' && cargo build"
if [ ! -x "$SERVER_BIN" ]; then
  echo "[acceptance] FAILED: server binary missing: $SERVER_BIN"
  exit 1
fi

if ! node -e "require.resolve('gltf-validator', {paths: ['$REPO_ROOT/tests']})" >/dev/null 2>&1; then
  run_logged "$LOG_DIR/npm-install-tests.log" bash -c \
    "cd '$REPO_ROOT/tests' && npm install --prefer-offline"
fi

step "2/8 Contract fixtures and unit test suites"

if [ "$SKIP_UNIT" != "1" ]; then
  run_logged "$LOG_DIR/fixtures-validate.log" python3 docs/spec/fixtures/validate.py
  run_logged "$LOG_DIR/pytest.log" "$VENV_PY" -m pytest tests/ -q
  run_logged "$LOG_DIR/cargo-test.log" bash -c "cd '$REPO_ROOT/server' && cargo test"
  run_logged "$LOG_DIR/web-test.log" bash -c "cd '$REPO_ROOT/web' && pnpm test"
fi

step "3/8 Start Rust shell and real Python worker (port $PORT)"

if command -v nvidia-smi >/dev/null 2>&1; then
  nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader,nounits \
    -i 0 -lms 500 >"$ARTIFACT_DIR/gpu-memory-mib.txt" 2>/dev/null &
  GPU_PID=$!
fi

SERVER_LAUNCH_EPOCH="$(python3 -c 'import time; print(f"{time.time():.3f}")')"
MOCAP_ENGINE_ROOT="$ENGINE_ROOT" \
MOCAP_WORKER_PYTHON="$ENGINE_PY" \
MOCAP_OUTPUT_DIR="$RUNTIME_DIR" \
MOCAP_WEB_DIST="$REPO_ROOT/web/dist" \
MOCAP_BIND="127.0.0.1:$PORT" \
RUST_LOG=info \
  "$SERVER_BIN" >"$LOG_DIR/server.stdout.log" 2>&1 &
SERVER_PID=$!

deadline=$(( $(date +%s) + READY_TIMEOUT ))
ready=0
while [ "$(date +%s)" -lt "$deadline" ]; do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    echo "[acceptance] FAILED: shell exited during startup"
    tail -n 60 "$LOG_DIR/server.stdout.log"
    exit 1
  fi
  health="$(curl -sf "http://127.0.0.1:$PORT/api/health" 2>/dev/null || true)"
  if [ -n "$health" ]; then
    printf '%s\n' "$health" >"$ARTIFACT_DIR/health.json"
    if state="$(printf '%s' "$health" | python3 -c '
import json, sys
from worker.protocol import CAMERA_BACKENDS
payload = json.load(sys.stdin)
worker = payload["worker"]
error = worker.get("last_error")
code = error.get("code") if isinstance(error, dict) else None
backend = worker.get("camera_backend")
print(payload["status"], worker["state"], backend, code)
ok = (
    payload["status"] == "ok"
    and worker["state"] == "ready"
    and backend in CAMERA_BACKENDS
    and code is None
)
raise SystemExit(0 if ok else 1)
')"; then
      echo "[acceptance] health: $state"
      ready=1
      break
    else
      echo "[acceptance] health: $state"
    fi
  fi
  sleep 2
done
if [ "$ready" != "1" ]; then
  echo "[acceptance] FAILED: worker did not become ready within ${READY_TIMEOUT}s"
  tail -n 60 "$LOG_DIR/server.stdout.log"
  exit 1
fi
SERVER_READY_EPOCH="$(python3 -c 'import time; print(f"{time.time():.3f}")')"

step "4/8 Run real Shell and Worker Playwright e2e loop"

if ! (
  cd "$REPO_ROOT/web"
  MOCAP_E2E_BASE_URL="http://127.0.0.1:$PORT" \
  MOCAP_ACCEPTANCE_DIR="$ARTIFACT_DIR" \
  MOCAP_EXAMPLE_VIDEO="$EXAMPLE_VIDEO" \
    pnpm exec playwright test --config playwright.real.config.ts
) >"$LOG_DIR/e2e.log" 2>&1; then
  echo "[acceptance] FAILED: real-backend Playwright e2e"
  tail -n 80 "$LOG_DIR/e2e.log"
  exit 1
fi

RUN_ID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["run_id"])' "$ARTIFACT_DIR/run.json")"
RUN_DIR="$RUNTIME_DIR/runs/$RUN_ID"
echo "[acceptance] run_id=$RUN_ID"
echo "[acceptance] run_dir=$RUN_DIR"

step "5/8 Verify run artifacts, metadata and logs"

if ! curl -sf "http://127.0.0.1:$PORT/api/runs/$RUN_ID" >"$ARTIFACT_DIR/run-api.json"; then
  echo "[acceptance] FAILED: GET /api/runs/$RUN_ID"
  exit 1
fi
run_logged "$LOG_DIR/artifacts-check.log" \
  "$VENV_PY" scripts/acceptance_check.py artifacts \
  "$RUNTIME_DIR" "$RUN_ID" "$EXAMPLE_VIDEO" "$ARTIFACT_DIR/example_flowhmr.glb" \
  --api-json "$ARTIFACT_DIR/run-api.json" \
  --health-json "$ARTIFACT_DIR/health.json" \
  --json-out "$ARTIFACT_DIR/artifacts-check.json"

step "6/8 Validate GLB structure and Khronos glTF-Validator"

run_logged "$LOG_DIR/glb-structure.log" \
  "$VENV_PY" scripts/acceptance_check.py structure \
  "$ARTIFACT_DIR/example_flowhmr.glb" \
  --json-out "$ARTIFACT_DIR/glb-structure.json"

if ! node tests/validate_glb.cjs "$ARTIFACT_DIR/example_flowhmr.glb" >"$ARTIFACT_DIR/glb-khronos.txt" 2>&1; then
  echo "[acceptance] FAILED: Khronos glTF-Validator reported errors"
  cat "$ARTIFACT_DIR/glb-khronos.txt"
  exit 1
fi
if ! python3 - "$ARTIFACT_DIR/glb-khronos.txt" <<'PY'
import json
import sys

lines = [line for line in open(sys.argv[1], encoding="utf-8").read().splitlines() if line.strip()]
report = json.loads(lines[0])
if report.get("errors") != 0 or report.get("warnings") != 0:
    print(f"[acceptance] FAILED: validator report {report}")
    raise SystemExit(1)
print(f"[acceptance] Khronos validator: {json.dumps(report, sort_keys=True)}")
PY
then
  exit 1
fi

step "7/8 Validate Blender import, per-frame skinning and headless render"

run_logged "$LOG_DIR/reference.log" \
  "$VENV_PY" scripts/acceptance_check.py reference \
  "$RUN_DIR/motion.npz" "$BODY_MODEL" "$ARTIFACT_DIR/blender-reference.npz" \
  --frames all --json-out "$ARTIFACT_DIR/blender-reference.json"

if ! blender -b --factory-startup --python-exit-code 1 \
  -P worker/glb/validate_glb_blender.py -- \
  "$ARTIFACT_DIR/example_flowhmr.glb" \
  --reference "$ARTIFACT_DIR/blender-reference.npz" \
  --json "$ARTIFACT_DIR/blender-validation.json" \
  >"$LOG_DIR/blender-validation.log" 2>&1; then
  echo "[acceptance] FAILED: Blender validation"
  tail -n 80 "$LOG_DIR/blender-validation.log"
  exit 1
fi
if ! "$VENV_PY" - "$ARTIFACT_DIR/blender-validation.json" <<'PY'
import json
import sys

report = json.load(open(sys.argv[1], encoding="utf-8"))
checks = [
    report.get("passed") is True,
    report.get("bones") == 52,
    report.get("vertices") == 6890,
    report.get("vertex_groups") == 52,
    "motion" in report.get("actions", []),
    report.get("animation") == "motion",
    report.get("frames_compared") == 151,
    report.get("worst_error_m", 1.0) < 1e-5,
]
if not all(checks):
    print(f"[acceptance] FAILED: Blender report {report}")
    raise SystemExit(1)
print(
    "[acceptance] Blender validation: "
    f"bones={report['bones']} vertices={report['vertices']} "
    f"frames={report['frames_compared']} worst={report['worst_error_m']:.3e} m"
)
PY
then
  exit 1
fi

for frame in 0 75 150; do
  run_logged "$LOG_DIR/blender-render-$frame.log" \
    blender -b --factory-startup --python-exit-code 1 \
    -P scripts/acceptance_render.py -- \
    "$ARTIFACT_DIR/example_flowhmr.glb" \
    "$ARTIFACT_DIR/blender-frame-$frame.png" "$frame"
  if [ ! -s "$ARTIFACT_DIR/blender-frame-$frame.png" ]; then
    echo "[acceptance] FAILED: missing Blender render frame $frame"
    exit 1
  fi
done

step "8/8 Shut down cleanly and write acceptance record"

stop_server
if [ -n "${GPU_PID:-}" ] && kill -0 "$GPU_PID" 2>/dev/null; then
  kill "$GPU_PID" 2>/dev/null || true
  wait "$GPU_PID" 2>/dev/null || true
fi
GPU_PID=""

if ! grep -q "worker exited during shutdown status=exit code 0" "$RUNTIME_DIR/shell.log"; then
  echo "[acceptance] FAILED: clean worker shutdown was not observed"
  tail -n 40 "$RUNTIME_DIR/shell.log"
  exit 1
fi

if ! "$VENV_PY" - "$ARTIFACT_DIR" "$RUNTIME_DIR" "$PORT" \
  "$SERVER_LAUNCH_EPOCH" "$SERVER_READY_EPOCH" <<'PY'
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

artifact_dir = Path(sys.argv[1])
runtime_dir = Path(sys.argv[2])
port = sys.argv[3]
launch_epoch = float(sys.argv[4])
ready_epoch = float(sys.argv[5])

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def last_line(path):
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return lines[-1] if lines else ""

run_summary = read_json(artifact_dir / "run.json")
artifacts = read_json(artifact_dir / "artifacts-check.json")
structure = read_json(artifact_dir / "glb-structure.json")
blender = read_json(artifact_dir / "blender-validation.json")
reference = read_json(artifact_dir / "blender-reference.json")
health = read_json(artifact_dir / "health.json")
expected_backend = health["worker"].get("camera_backend")
if run_summary["camera_backend"] != expected_backend:
    raise SystemExit(
        f"[acceptance] FAILED: run camera_backend {run_summary['camera_backend']!r} "
        f"does not match health {expected_backend!r}"
    )
if (artifacts.get("api") or {}).get("camera_backend") != expected_backend:
    raise SystemExit(
        f"[acceptance] FAILED: API camera_backend "
        f"{(artifacts.get('api') or {}).get('camera_backend')!r} does not match health "
        f"{expected_backend!r}"
    )
if expected_backend == "static":
    camera_gap = (
        "camera backend resolved to static: Pi4 weight is absent from "
        "engine/flowhmr/ckpts/pi4 and pycolmap is not importable; map.md mentions vggt, "
        "frozen contract section 1.3 resolves pi4 -> simplevo -> static and the worker "
        "implements the frozen contract."
    )
else:
    camera_gap = (
        f"camera backend resolved to {expected_backend} via frozen contract section 1.3 "
        "resolution order pi4 -> simplevo -> static."
    )

shell_log = (runtime_dir / "shell.log").read_text(encoding="utf-8")
stamp = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z)")
spawned_at = None
ready_at = None
for line in shell_log.splitlines():
    match = stamp.match(line)
    if not match:
        continue
    moment = datetime.fromisoformat(match.group(1).replace("Z", "+00:00"))
    if "spawned worker process" in line:
        spawned_at = moment
    if "worker ready" in line:
        ready_at = moment
worker_load_seconds = (
    (ready_at - spawned_at).total_seconds() if spawned_at and ready_at else None
)

peak_gpu_mib = None
gpu_file = artifact_dir / "gpu-memory-mib.txt"
if gpu_file.is_file():
    values = []
    for line in gpu_file.read_text(encoding="utf-8").splitlines():
        match = re.match(r"\s*(\d+)", line)
        if match:
            values.append(int(match.group(1)))
    if values:
        peak_gpu_mib = max(values)

logs = artifact_dir / "logs"
test_summary = {
    "fixtures": last_line(logs / "fixtures-validate.log") if (logs / "fixtures-validate.log").is_file() else "skipped",
    "pytest": last_line(logs / "pytest.log") if (logs / "pytest.log").is_file() else "skipped",
    "cargo_test": [
        line.strip()
        for line in (logs / "cargo-test.log").read_text(encoding="utf-8").splitlines()
        if line.strip().startswith("test result:")
    ] if (logs / "cargo-test.log").is_file() else ["skipped"],
    "web_test": next(
        (
            line.strip()
            for line in (logs / "web-test.log").read_text(encoding="utf-8").splitlines()
            if "Tests " in line and "passed" in line
        ),
        "",
    ) if (logs / "web-test.log").is_file() else "skipped",
    "e2e": next(
        (
            line.strip()
            for line in reversed((logs / "e2e.log").read_text(encoding="utf-8").splitlines())
            if "passed" in line
        ),
        last_line(logs / "e2e.log"),
    ) if (logs / "e2e.log").is_file() else "",
}

screenshot_names = [
    "web-idle-upload.png",
    "web-upload-active.png",
    "web-running.png",
    "web-preview.png",
    "web-preview-t0.png",
    "web-preview-t1.png",
    "blender-frame-0.png",
    "blender-frame-75.png",
    "blender-frame-150.png",
]
screenshots = [str((artifact_dir / name).resolve()) for name in screenshot_names if (artifact_dir / name).is_file()]

summary = {
    "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "artifact_dir": str(artifact_dir.resolve()),
    "run_id": run_summary["run_id"],
    "run_dir": artifacts["run_dir"],
    "base_url": f"http://127.0.0.1:{port}",
    "environment": (artifact_dir / "environment.txt").read_text(encoding="utf-8").splitlines(),
    "environment_notes": [
        "python scripts/provision.py --check exited 0: required runtime components OK; optional Pi4 weight is not placed in engine/flowhmr/ckpts/pi4 (staging file exists under engine/.downloads/pi4/model.safetensors).",
        "Acceptance reused the pre-provisioned engine snapshot (engine is a symlink to the shared runtime; du -shL engine shows 15G including staging files); from-zero provisioning was not re-run on this ticket.",
        "Reference provisioning timing from docs/setup.md (2026-12-06): full provision 4.5 min / 11 GB, weights download 254.8 s, smoke M0-M6 pass with M6 34.0 s / 10,125 MiB peak.",
    ],
    "startup": {
        "shell_to_health_ready_seconds": round(ready_epoch - launch_epoch, 2),
        "worker_load_seconds": round(worker_load_seconds, 2) if worker_load_seconds is not None else None,
        "peak_gpu_memory_mib": peak_gpu_mib,
        "health": health,
    },
    "run": {
        "status": run_summary["status"],
        "camera_backend": run_summary["camera_backend"],
        "num_frames": run_summary["num_frames"],
        "fps": run_summary["fps"],
        "duration_ms": run_summary["duration_ms"],
        "browser_wall_ms": run_summary["browser_wall_ms"],
        "upload_ms": run_summary["upload_ms"],
        "observed_detail_snapshots": run_summary["observed_detail_snapshots"],
        "observed_stage_names": [
            stage["name"]
            for stage in run_summary["observed_stage_history"][-1]["stages"]
        ],
        "preview": run_summary["preview"],
    },
    "glb": {
        "downloaded_path": str((artifact_dir / "example_flowhmr.glb").resolve()),
        "run_path": str((Path(artifacts["run_dir"]) / "motion.glb").resolve()),
        "size_bytes": structure["size_bytes"],
        "sha256": structure["sha256"],
        "frames": structure["frames"],
        "joints": structure["joints"],
        "vertices": structure["vertices"],
        "triangles": structure["triangles"],
        "animation": structure["animation"],
        "channels": structure["channels"],
        "max_influences": structure["max_influences"],
        "npz_size_bytes": artifacts["npz_size_bytes"],
        "khronos_validator": json.loads(
            (artifact_dir / "glb-khronos.txt").read_text(encoding="utf-8").splitlines()[0]
        ),
        "blender": {
            "passed": blender["passed"],
            "bones": blender["bones"],
            "vertices": blender["vertices"],
            "vertex_groups": blender["vertex_groups"],
            "actions": blender["actions"],
            "frames_compared": blender["frames_compared"],
            "worst_error_m": blender["worst_error_m"],
            "tolerance_m": blender["tolerance_m"],
            "reference_method": reference["method"],
            "reference_frames": len(reference["frames"]),
            "reference_bytes": reference["reference_bytes"],
        },
    },
    "tests": test_summary,
    "screenshots": screenshots,
    "artifacts": {
        "downloaded_glb": str((artifact_dir / "example_flowhmr.glb").resolve()),
        "run_api": str((artifact_dir / "run-api.json").resolve()),
        "run_summary": str((artifact_dir / "run.json").resolve()),
        "artifacts_check": str((artifact_dir / "artifacts-check.json").resolve()),
        "glb_structure": str((artifact_dir / "glb-structure.json").resolve()),
        "khronos_report": str((artifact_dir / "glb-khronos.txt").resolve()),
        "provision_check": str((artifact_dir / "provision-check.txt").resolve()),
        "blender_reference": str((artifact_dir / "blender-reference.npz").resolve()),
        "blender_validation": str((artifact_dir / "blender-validation.json").resolve()),
        "logs_dir": str(logs.resolve()),
        "runtime_dir": str(runtime_dir.resolve()),
    },
    "gaps": [
        camera_gap,
        "headless Blender renders were produced at frames 0, 75 and 150; manual human visual confirmation in the Blender GUI remains outstanding.",
    ],
}

(artifact_dir / "summary.json").write_text(
    json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
)

lines = [
    "# mocap_studio v1 acceptance record",
    "",
    f"- generated_at: {summary['generated_at']}",
    f"- artifact_dir: `{summary['artifact_dir']}`",
    f"- base_url: {summary['base_url']}",
    f"- run_id: `{summary['run_id']}`",
    f"- run_dir: `{summary['run_dir']}`",
    "",
    "## Environment",
    "",
    "```text",
    *summary["environment"],
    "```",
    "",
    "## Startup",
    "",
    f"- shell_to_health_ready_seconds: {summary['startup']['shell_to_health_ready_seconds']}",
    f"- worker_load_seconds: {summary['startup']['worker_load_seconds']}",
    f"- peak_gpu_memory_mib: {summary['startup']['peak_gpu_memory_mib']}",
    f"- camera_backend: {summary['run']['camera_backend']}",
    f"- device: {health['worker'].get('device')}",
    "",
    "## Environment notes",
    "",
    *[f"- {item}" for item in summary["environment_notes"]],
    "",
    "## Run",
    "",
    f"- status: {summary['run']['status']}",
    f"- num_frames: {summary['run']['num_frames']} / fps: {summary['run']['fps']}",
    f"- duration_ms: {summary['run']['duration_ms']} (browser wall {summary['run']['browser_wall_ms']} ms)",
    f"- upload_ms: {summary['run']['upload_ms']}",
    f"- observed_detail_snapshots: {summary['run']['observed_detail_snapshots']}",
    f"- observed stages: {', '.join(summary['run']['observed_stage_names'])}",
    f"- preview animation: {summary['run']['preview']['animation']} (auto_loop={summary['run']['preview']['auto_loop']}, screenshots_changed={summary['run']['preview']['screenshots_changed']})",
    "",
    "## GLB",
    "",
    f"- downloaded: `{summary['glb']['downloaded_path']}`",
    f"- run file: `{summary['glb']['run_path']}`",
    f"- size_bytes: {summary['glb']['size_bytes']}",
    f"- npz_size_bytes: {summary['glb']['npz_size_bytes']}",
    f"- sha256: `{summary['glb']['sha256']}`",
    f"- frames: {summary['glb']['frames']} / joints: {summary['glb']['joints']} / vertices: {summary['glb']['vertices']} / triangles: {summary['glb']['triangles']}",
    f"- animation: {summary['glb']['animation']} / channels: {summary['glb']['channels']} / max_influences: {summary['glb']['max_influences']}",
    f"- Khronos validator: `{json.dumps(summary['glb']['khronos_validator'], sort_keys=True)}`",
    f"- Blender: passed={summary['glb']['blender']['passed']} bones={summary['glb']['blender']['bones']} vertices={summary['glb']['blender']['vertices']} vertex_groups={summary['glb']['blender']['vertex_groups']} actions={summary['glb']['blender']['actions']}",
    f"- Blender per-frame error: {summary['glb']['blender']['frames_compared']} frames compared, worst {summary['glb']['blender']['worst_error_m']:.3e} m (tolerance {summary['glb']['blender']['tolerance_m']:.1e} m)",
    f"- Blender reference: {summary['glb']['blender']['reference_method']} ({summary['glb']['blender']['reference_frames']} frames, {summary['glb']['blender']['reference_bytes']} bytes)",
    "",
    "## Tests",
    "",
    f"- fixtures: {summary['tests']['fixtures']}",
    f"- pytest: {summary['tests']['pytest']}",
    f"- cargo test: {'; '.join(summary['tests']['cargo_test'])}",
    f"- web test: {summary['tests']['web_test']}",
    f"- e2e: {summary['tests']['e2e']}",
    "",
    "## Screenshots",
    "",
    *[f"- `{path}`" for path in summary["screenshots"]],
    "",
    "## Gaps vs v1 target",
    "",
    *[f"- {item}" for item in summary["gaps"]],
    "",
]
(artifact_dir / "summary.md").write_text("\n".join(lines), encoding="utf-8")
print(f"[acceptance] wrote {artifact_dir / 'summary.md'} and {artifact_dir / 'summary.json'}")
PY
then
  exit 1
fi

echo "[acceptance] PASS"
echo "[acceptance] record: $ARTIFACT_DIR/summary.md"
echo "[acceptance] artifacts: $ARTIFACT_DIR"
