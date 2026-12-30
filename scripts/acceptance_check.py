#!/usr/bin/env python3
"""验收脚本的 GLB、参考蒙皮与 Run 产物检查工具。

子命令：

    structure <glb> [--json-out <path>]
    reference <motion.npz> <model.npz> <out.npz> [--frames all|0,75,150]
    artifacts <output_dir> <run_id> <source_video> <downloaded_glb> [--api-json <path>] [--json-out <path>]

所有运行期输出为单行或格式化 JSON 与 ASCII 诊断文本；失败以非零退出码结束。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import glb_reader, lbs_reference  # noqa: E402
from worker.protocol import CAMERA_BACKENDS, FIXED_PARAMS, STAGE_NAMES

STAGES = STAGE_NAMES
MAX_INFLUENCES = 4


class AcceptanceFailure(RuntimeError):
    pass


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AcceptanceFailure(message)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path | None, payload: dict) -> None:
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def check_structure(glb_path: Path) -> dict:
    blob = glb_path.read_bytes()
    document, binary = glb_reader.parse_glb(blob)
    _require(document["asset"]["version"] == "2.0", "asset.version must be 2.0")
    _require(document["asset"]["generator"] == "mocap_studio", "unexpected asset.generator")
    _require(document["scene"] == 0 and len(document["scenes"]) == 1, "expected one scene")
    scene_nodes = document["scenes"][0]["nodes"]
    _require(len(scene_nodes) == 2, "scene must contain SMPL_H and SMPL_H_body")
    armature = document["nodes"][scene_nodes[0]]
    mesh_node = document["nodes"][scene_nodes[1]]
    _require(armature["name"] == "SMPL_H", "armature node must be named SMPL_H")
    _require(mesh_node["name"] == "SMPL_H_body", "mesh node must be named SMPL_H_body")
    _require("mesh" in mesh_node and "skin" in mesh_node, "mesh node must be skinned")

    _require(len(document["skins"]) == 1, "expected exactly one skin")
    skin = document["skins"][0]
    _require(len(skin["joints"]) == 52, "skin must have 52 joints")
    _require(document["nodes"][skin["skeleton"]]["name"] == "Pelvis", "skeleton must be Pelvis")
    inverse_bind = glb_reader.read_accessor(document, binary, skin["inverseBindMatrices"])
    _require(inverse_bind.shape == (52, 4, 4), "inverseBindMatrices must be 52 MAT4")

    _require(len(document["meshes"]) == 1, "expected exactly one mesh")
    primitives = document["meshes"][0]["primitives"]
    _require(len(primitives) == 1, "expected exactly one primitive")
    primitive = primitives[0]
    _require(primitive["mode"] == 4, "primitive mode must be TRIANGLES")
    attributes = primitive["attributes"]
    _require(
        set(attributes) == {"POSITION", "NORMAL", "JOINTS_0", "WEIGHTS_0"},
        f"unexpected vertex attributes: {sorted(attributes)}",
    )
    positions = glb_reader.read_accessor(document, binary, attributes["POSITION"])
    normals = glb_reader.read_accessor(document, binary, attributes["NORMAL"])
    joints = glb_reader.read_accessor(document, binary, attributes["JOINTS_0"]).astype(np.int64)
    weights = glb_reader.read_accessor(document, binary, attributes["WEIGHTS_0"]).astype(np.float64)
    indices = glb_reader.read_accessor(document, binary, primitive["indices"])
    _require(positions.shape == (6890, 3), f"POSITION shape {positions.shape} != (6890, 3)")
    _require(normals.shape == (6890, 3), f"NORMAL shape {normals.shape} != (6890, 3)")
    _require(joints.shape == (6890, 4), f"JOINTS_0 shape {joints.shape} != (6890, 4)")
    _require(weights.shape == (6890, 4), f"WEIGHTS_0 shape {weights.shape} != (6890, 4)")
    _require(indices.shape == (13776 * 3,), f"index count {indices.shape} != 41328")
    _require(int(indices.max()) < 6890 and int(indices.min()) >= 0, "index out of range")
    _require(np.isfinite(positions).all() and np.isfinite(normals).all(), "non-finite position")
    _require(np.allclose(weights.sum(axis=1), 1.0, atol=1e-6), "weights rows must sum to 1")
    _require(((weights > 0).sum(axis=1) <= MAX_INFLUENCES).all(), "too many influences")
    _require(int(joints.min()) >= 0 and int(joints.max()) < 52, "joint index out of range")
    _require(bool((joints[weights == 0.0] == 0).all()), "zero-weight slots must use joint 0")
    _require(
        np.allclose(np.linalg.norm(normals, axis=1), 1.0, atol=1e-4),
        "normals must be unit length",
    )

    _require(len(document["materials"]) == 1, "expected exactly one material")
    material = document["materials"][0]
    pbr = material["pbrMetallicRoughness"]
    _require(material["doubleSided"] is True, "material must be doubleSided")
    _require(pbr["metallicFactor"] == 0.0, "metallicFactor must be 0")
    _require(abs(pbr["roughnessFactor"] - 0.85) < 1e-9, "roughnessFactor must be 0.85")

    _require(len(document["animations"]) == 1, "expected exactly one animation")
    animation = document["animations"][0]
    _require(animation["name"] == "motion", "animation name must be motion")
    rotations = [c for c in animation["channels"] if c["target"]["path"] == "rotation"]
    translations = [c for c in animation["channels"] if c["target"]["path"] == "translation"]
    _require(len(animation["channels"]) == 53, "animation must have 53 channels")
    _require(len(rotations) == 52 and len(translations) == 1, "expected 52 rotation + 1 translation")
    _require(
        translations[0]["target"]["node"] == skin["skeleton"],
        "translation channel must target Pelvis",
    )
    for sampler in animation["samplers"]:
        _require(sampler["interpolation"] == "LINEAR", "sampler interpolation must be LINEAR")
    times = glb_reader.animation_times(document, binary)
    frames = int(len(times))
    _require(frames >= 1, "animation must have at least one frame")
    _require(abs(float(times[0])) < 1e-7, "animation must start at t=0")
    _require(
        abs(float(times[-1]) - (frames - 1) / 30.0) < 1e-5,
        "animation must end at (F-1)/30 seconds",
    )
    input_accessor = document["accessors"][animation["samplers"][0]["input"]]
    _require(
        abs(input_accessor["min"][0] - float(times[0])) < 1e-7
        and abs(input_accessor["max"][0] - float(times[-1])) < 1e-5,
        "animation input accessor min/max mismatch",
    )

    return {
        "glb": str(glb_path.resolve()),
        "size_bytes": len(blob),
        "sha256": hashlib.sha256(blob).hexdigest(),
        "generator": document["asset"]["generator"],
        "joints": len(skin["joints"]),
        "vertices": int(len(positions)),
        "triangles": int(len(indices) // 3),
        "max_influences": int((weights > 0).sum(axis=1).max()),
        "animation": animation["name"],
        "channels": len(animation["channels"]),
        "frames": frames,
        "fps": 30,
        "duration_seconds": (frames - 1) / 30.0,
    }


def _load_body_model(path: Path) -> dict:
    with np.load(path, allow_pickle=True) as data:
        files = set(data.files)
        for key in ("v_template", "shapedirs", "J_regressor", "weights", "kintree_table"):
            _require(key in files, f"body model missing key {key}")
        tree = np.asarray(data["kintree_table"])
        parents = tree[0].astype(np.int64)
        parents[0] = -1
        model = {
            "v_template": np.asarray(data["v_template"], dtype=np.float64),
            "shapedirs": np.asarray(data["shapedirs"], dtype=np.float64),
            "J_regressor": np.asarray(data["J_regressor"], dtype=np.float64),
            "weights": np.asarray(data["weights"], dtype=np.float64),
            "parents": parents,
        }
    _require(model["weights"].shape == (6890, 52), "real body model weights shape mismatch")
    return model


def check_reference(motion_path: Path, model_path: Path, out_path: Path, frames_arg: str) -> dict:
    model = _load_body_model(model_path)
    weights = model["weights"]
    order = np.argsort(-weights, axis=1, kind="stable")[:, :MAX_INFLUENCES]
    kept = np.take_along_axis(weights, order, axis=1)
    dropped_mass = float((weights.sum(axis=1) - kept.sum(axis=1)).max())
    kept = kept / kept.sum(axis=1, keepdims=True)
    clipped = np.zeros_like(weights)
    np.put_along_axis(clipped, order, kept, axis=1)
    reference_model = dict(model, weights=clipped)

    with np.load(motion_path, allow_pickle=True) as data:
        motion = {key: data[key] for key in data.files}
    poses = np.asarray(motion["poses"], dtype=np.float64)
    total_frames = int(poses.shape[0])
    if frames_arg == "all":
        frames = list(range(total_frames))
    else:
        frames = [int(item) for item in frames_arg.split(",") if item.strip()]
    _require(bool(frames), "no frames selected")
    _require(all(0 <= frame < total_frames for frame in frames), "frame out of range")

    vertices = lbs_reference.reference_vertices(reference_model, motion, frames)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out_path,
        frames=np.asarray(frames, dtype=np.int64),
        **{f"f{frame}": vertices[frame] for frame in frames},
    )
    return {
        "motion_npz": str(motion_path.resolve()),
        "body_model": str(model_path.resolve()),
        "reference_npz": str(out_path.resolve()),
        "reference_bytes": out_path.stat().st_size,
        "frames": frames,
        "max_influences": MAX_INFLUENCES,
        "dropped_weight_mass": dropped_mass,
        "method": "independent numpy LBS with top-4 clipped weights in float64",
    }


def check_artifacts(
    output_dir: Path,
    run_id: str,
    source_video: Path,
    downloaded_glb: Path,
    api_json: Path | None,
    health_json: Path | None = None,
) -> dict:
    run_dir = output_dir / "runs" / run_id
    ext = source_video.suffix.lower()
    _require(ext in (".mp4", ".mov"), "source video must be .mp4 or .mov")
    required = ["input" + ext, "motion.npz", "motion.glb", "log.txt", "meta.json"]
    for name in required:
        _require((run_dir / name).is_file(), f"run directory missing {name}")
    _require((run_dir / "work").is_dir(), "run directory missing work/")

    _require(downloaded_glb.is_file(), "downloaded GLB is missing")
    downloaded_bytes = downloaded_glb.read_bytes()
    server_glb_bytes = (run_dir / "motion.glb").read_bytes()
    _require(downloaded_bytes == server_glb_bytes, "downloaded GLB differs from run motion.glb")

    source_bytes = source_video.read_bytes()
    input_bytes = (run_dir / ("input" + ext)).read_bytes()
    _require(source_bytes == input_bytes, "run input differs from source example.mp4")

    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    _require(meta["run_id"] == run_id, "meta.run_id mismatch")
    _require(meta["filename"] == source_video.name, "meta.filename mismatch")
    _require(meta["video_stem"] == "example", "meta.video_stem must be example")
    _require(meta["status"] == "succeeded", "meta.status must be succeeded")
    _require(meta["stage"] == "glb_export", "meta.stage must be glb_export")
    _require(meta["progress"] == 100, "meta.progress must be 100")
    _require(meta["error"] is None, "meta.error must be null")
    _require(meta["params"] == FIXED_PARAMS, "meta.params mismatch")
    meta_backend = meta["engine"]["camera_backend"]
    _require(
        meta_backend in CAMERA_BACKENDS,
        f"meta camera_backend {meta_backend!r} is not in the contract backend enum",
    )
    _require(meta["engine"]["detector"] == "yolo26m", "meta detector must be yolo26m")
    _require(meta["input"]["file"] == "input" + ext, "meta.input.file mismatch")
    _require(meta["input"]["size_bytes"] == len(source_bytes), "meta.input.size_bytes mismatch")
    _require(
        meta["input"]["sha256"] == hashlib.sha256(source_bytes).hexdigest(),
        "meta.input.sha256 mismatch",
    )
    _require(meta["created_at"] and meta["started_at"] and meta["finished_at"], "meta timestamps missing")
    result = meta["result"]
    _require(result["num_frames"] == 151, "meta.result.num_frames must be 151")
    _require(result["fps"] == 30, "meta.result.fps must be 30")
    _require(isinstance(result["duration_ms"], int) and result["duration_ms"] > 0, "bad duration")
    for kind, filename in (("glb", "motion.glb"), ("npz", "motion.npz")):
        info = result["artifacts"][kind]
        data = (run_dir / filename).read_bytes()
        _require(info["file"] == filename, f"meta artifact {kind} file mismatch")
        _require(info["size_bytes"] == len(data), f"meta artifact {kind} size mismatch")
        _require(info["sha256"] == hashlib.sha256(data).hexdigest(), f"meta artifact {kind} sha mismatch")

    with np.load(run_dir / "motion.npz", allow_pickle=False) as motion:
        poses = np.asarray(motion["poses"])
        trans = np.asarray(motion["trans"])
        betas = np.asarray(motion["betas"])
        _require(poses.shape == (151, 52, 3), f"poses shape {poses.shape} != (151, 52, 3)")
        _require(trans.shape == (151, 3), f"trans shape {trans.shape} != (151, 3)")
        _require(betas.shape == (1, 16), f"betas shape {betas.shape} != (1, 16)")
        if "num_frames" in motion.files:
            _require(int(np.asarray(motion["num_frames"]).reshape(-1)[0]) == 151, "num_frames mismatch")
        _require(np.isfinite(poses).all() and np.isfinite(trans).all(), "non-finite motion data")

    log_text = (run_dir / "log.txt").read_text(encoding="utf-8")
    _require(f"=== run {run_id} start " in log_text, "run log missing start banner")
    _require(
        f"=== run {run_id} end status=succeeded duration_ms={result['duration_ms']} ===" in log_text,
        "run log missing end banner",
    )
    _require("Traceback" not in log_text, "run log contains Traceback")
    for stage in STAGES:
        _require(f"[stage] {stage} running 0 " in log_text, f"run log missing {stage} running@0")
        _require(
            f"[stage] {stage} completed 100 " in log_text,
            f"run log missing {stage} completed@100",
        )
    _require(
        f"[stage] glb_export completed 100 GLB written ({len(server_glb_bytes)} bytes)" in log_text,
        "run log GLB size line mismatch",
    )

    shell_log = (output_dir / "shell.log").read_text(encoding="utf-8")
    _require(
        "worker ready" in shell_log and f"camera_backend={meta_backend}" in shell_log,
        "shell.log not ready for meta camera_backend",
    )
    _require(f"run succeeded run_id={run_id}" in shell_log, "shell.log missing run succeeded")
    _require((output_dir / "worker.log").is_file(), "worker.log missing")
    _require((output_dir / "mocap.db").is_file(), "mocap.db missing")

    api_summary = None
    if api_json is not None:
        api = json.loads(api_json.read_text(encoding="utf-8"))
        _require(api["id"] == run_id, "API run id mismatch")
        _require(api["status"] == "succeeded", "API status must be succeeded")
        _require(api["error"] is None, "API error must be null")
        _require(
            api["camera_backend"] == meta_backend,
            "API camera_backend must match meta camera_backend",
        )
        _require(api["num_frames"] == 151, "API num_frames must be 151")
        _require(api["fps"] == 30, "API fps must be 30")
        _require(api["duration_ms"] == result["duration_ms"], "API duration_ms mismatch")
        _require(api["progress"] == 100, "API progress must be 100")
        _require(api["stage"] == "glb_export", "API stage must be glb_export")
        _require(api["params"] == FIXED_PARAMS, "API params mismatch")
        _require(
            [stage["name"] for stage in api["stages"]] == list(STAGES),
            "API stage order mismatch",
        )
        for stage in api["stages"]:
            _require(stage["status"] == "completed", f"API stage {stage['name']} not completed")
            _require(stage["progress"] == 100, f"API stage {stage['name']} progress not 100")
            _require(stage["started_at"] and stage["finished_at"], "API stage timestamps missing")
        _require(api["artifacts"]["glb"]["size_bytes"] == len(server_glb_bytes), "API GLB size mismatch")
        api_summary = {
            "status": api["status"],
            "camera_backend": api["camera_backend"],
            "num_frames": api["num_frames"],
            "duration_ms": api["duration_ms"],
            "stages": [
                {"name": s["name"], "status": s["status"], "progress": s["progress"]}
                for s in api["stages"]
            ],
        }

    if health_json is not None:
        health = json.loads(health_json.read_text(encoding="utf-8"))
        _require(
            health["status"] == "ok" and health["worker"]["state"] == "ready",
            "health.json must report ready",
        )
        _require(
            health["worker"]["camera_backend"] == meta_backend,
            "health camera_backend must match meta camera_backend",
        )

    return {
        "run_id": run_id,
        "run_dir": str(run_dir.resolve()),
        "input": {
            "file": "input" + ext,
            "size_bytes": len(source_bytes),
            "sha256": hashlib.sha256(source_bytes).hexdigest(),
        },
        "downloaded_glb": str(downloaded_glb.resolve()),
        "downloaded_matches_server": True,
        "glb_size_bytes": len(server_glb_bytes),
        "glb_sha256": hashlib.sha256(server_glb_bytes).hexdigest(),
        "npz_size_bytes": (run_dir / "motion.npz").stat().st_size,
        "npz_frames": 151,
        "log_checked": True,
        "meta_status": meta["status"],
        "api": api_summary,
        "files": sorted(
            str(path.relative_to(run_dir)) for path in run_dir.rglob("*") if path.is_file()
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    structure = sub.add_parser("structure")
    structure.add_argument("glb")
    structure.add_argument("--json-out")

    reference = sub.add_parser("reference")
    reference.add_argument("motion_npz")
    reference.add_argument("model_npz")
    reference.add_argument("out_npz")
    reference.add_argument("--frames", default="all")
    reference.add_argument("--json-out")

    artifacts = sub.add_parser("artifacts")
    artifacts.add_argument("output_dir")
    artifacts.add_argument("run_id")
    artifacts.add_argument("source_video")
    artifacts.add_argument("downloaded_glb")
    artifacts.add_argument("--api-json")
    artifacts.add_argument("--health-json")
    artifacts.add_argument("--json-out")

    args = parser.parse_args(argv)
    try:
        if args.command == "structure":
            result = check_structure(Path(args.glb))
            json_out = args.json_out
        elif args.command == "reference":
            result = check_reference(
                Path(args.motion_npz),
                Path(args.model_npz),
                Path(args.out_npz),
                args.frames,
            )
            json_out = args.json_out
        else:
            result = check_artifacts(
                Path(args.output_dir),
                args.run_id,
                Path(args.source_video),
                Path(args.downloaded_glb),
                Path(args.api_json) if args.api_json else None,
                Path(args.health_json) if args.health_json else None,
            )
            json_out = args.json_out
    except (AcceptanceFailure, KeyError, ValueError, OSError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    _write_json(Path(json_out) if json_out else None, result)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
