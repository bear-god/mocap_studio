"""Tests for the pure-Python SMPL-H -> GLB exporter (ticket 06).

Everything here runs on a synthetic body model with the real SMPL-H shapes, so
the suite needs no GPU, no torch and no MANO-licensed ``model.npz`` (one optional
real-model regression skips itself when ``engine/.../model.npz`` is absent):

- structure: GLB container, 52-joint skin, 6890/13776 mesh, one ``motion`` clip;
- geometry: rest positions/normals/indices/weights/IBMs decoded from the file;
- skinning: per-frame vertices from the GLB vs an independent numpy LBS reference
  (< 1e-6 m);
- contract edges: determinism, ``--inplace``, animation name, staged errors;
- CLI (subprocess, atomic write) and the repo's real 155-frame demo motion.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from tests import glb_reader, lbs_reference, synthetic
from worker.glb import (
    BodyModelInvalidError,
    BodyModelMissingError,
    MotionInvalidError,
    SkinWeightsError,
    UnsupportedJointCountError,
    build_glb,
    export_npz_to_glb,
    load_body_model,
    validated_body_model,
)
from worker.glb.smplh_glb import DROPPED_WEIGHT_TOLERANCE, JOINT_NAMES

ROOT = Path(__file__).resolve().parents[1]
DEMO_NPZ = (ROOT / "FlowHMR" / "data" / "rendering_data" / "examples"
            / "motions" / "flowhmr_demo.npz")
REAL_MODEL = (ROOT / "engine" / "flowhmr" / "assets" / "body_models" / "smplh"
              / "neutral" / "model.npz")
VALIDATOR = Path(__file__).resolve().parent / "validate_glb.cjs"


# --------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def model_arrays() -> dict:
    return synthetic.synthetic_body_model()


@pytest.fixture(scope="module")
def model(model_arrays) -> dict:
    return validated_body_model(model_arrays, source="synthetic")


@pytest.fixture(scope="module")
def motion() -> dict:
    return synthetic.synthetic_motion(frames=6)


@pytest.fixture(scope="module")
def exported(model, motion):
    blob, stats = build_glb(model, motion)
    document, binary = glb_reader.parse_glb(blob)
    return blob, stats, document, binary


def _primitive(document):
    return document["meshes"][0]["primitives"][0]


def _accessor(document, binary, index):
    return glb_reader.read_accessor(document, binary, index)


def _channel_value(document, binary, node, path):
    """Sampled output values for the single channel targeting ``node``/``path``."""
    animation = document["animations"][0]
    for channel in animation["channels"]:
        target = channel["target"]
        if target["node"] == node and target["path"] == path:
            sampler = animation["samplers"][channel["sampler"]]
            return _accessor(document, binary, sampler["output"])
    raise AssertionError(f"no {path} channel for node {node}")


# ------------------------------------------------------------------- structure
def test_glb_container_is_valid(exported):
    blob, stats, document, binary = exported
    assert blob[:4] == b"glTF"
    import struct
    version, total = struct.unpack_from("<II", blob, 4)
    assert version == 2
    assert total == len(blob)
    assert document["asset"]["version"] == "2.0"
    assert document["asset"]["generator"].startswith("mocap_studio")
    assert document["buffers"][0]["byteLength"] == len(binary)
    assert stats["glb_bytes"] == len(blob)
    assert stats["vertices"] == 6890 and stats["triangles"] == 13776


def test_scene_has_armature_and_root_skinned_mesh(exported):
    _, _, document, _ = exported
    assert document["scene"] == 0
    scene_nodes = document["scenes"][0]["nodes"]
    assert len(scene_nodes) == 2, "scene should hold exactly the armature and the mesh"
    armature, mesh_node = document["nodes"][scene_nodes[0]], document["nodes"][scene_nodes[1]]
    assert armature["name"] == "SMPL_H"
    assert mesh_node["name"] == "SMPL_H_body"
    # The skinned mesh is a scene root, otherwise the validator warns
    # NODE_SKINNED_MESH_NON_ROOT.
    assert "mesh" in mesh_node and "skin" in mesh_node
    assert len(document["nodes"]) == 54


def test_joint_hierarchy_uses_smplh_parents(exported, model):
    _, _, document, _ = exported
    assert [document["nodes"][1 + joint]["name"] for joint in range(52)] == list(JOINT_NAMES)
    for joint, parent in enumerate(model["parents"]):
        node = document["nodes"][1 + joint]
        if parent < 0:
            assert document["nodes"][0]["children"] == [1]
            continue
        assert 1 + joint in document["nodes"][1 + parent]["children"]
    # joint translations are parent-relative rest offsets
    _, joints, offsets = lbs_reference.rest_vertices_joints_offsets(model, np.zeros(16))
    for joint in range(52):
        assert np.allclose(document["nodes"][1 + joint]["translation"], offsets[joint], atol=1e-6)


def test_skin_and_animation_contract(exported):
    _, _, document, binary = exported
    assert len(document["skins"]) == 1
    skin = document["skins"][0]
    assert skin["joints"] == list(range(1, 53))
    assert skin["skeleton"] == 1
    assert len(document["animations"]) == 1
    animation = document["animations"][0]
    assert animation["name"] == "motion"
    assert len(animation["samplers"]) == 53
    assert len(animation["channels"]) == 53
    rotations = [c for c in animation["channels"] if c["target"]["path"] == "rotation"]
    translations = [c for c in animation["channels"] if c["target"]["path"] == "translation"]
    assert len(rotations) == 52 and len(translations) == 1
    assert sorted(c["target"]["node"] for c in rotations) == list(range(1, 53))
    assert translations[0]["target"]["node"] == 1
    for sampler in animation["samplers"]:
        assert sampler["interpolation"] == "LINEAR"


def test_mesh_attributes_and_material(exported):
    _, _, document, binary = exported
    primitive = _primitive(document)
    assert set(primitive["attributes"]) == {"POSITION", "NORMAL", "JOINTS_0", "WEIGHTS_0"}
    assert "TEXCOORD_0" not in primitive["attributes"]
    assert primitive["mode"] == 4
    assert "textures" not in document and "images" not in document
    material = document["materials"][0]
    assert material["doubleSided"] is True
    pbr = material["pbrMetallicRoughness"]
    assert len(pbr["baseColorFactor"]) == 4
    assert pbr["metallicFactor"] == 0.0 and pbr["roughnessFactor"] == pytest.approx(0.85)
    accessors = document["accessors"]
    assert accessors[primitive["attributes"]["JOINTS_0"]]["componentType"] == 5121
    assert accessors[primitive["attributes"]["WEIGHTS_0"]]["componentType"] == 5126
    assert accessors[primitive["indices"]]["componentType"] == 5123


# -------------------------------------------------------------------- geometry
def test_rest_positions_normals_and_indices(exported, model, motion):
    _, _, document, binary = exported
    primitive = _primitive(document)
    positions = _accessor(document, binary, primitive["attributes"]["POSITION"]).astype(np.float64)
    normals = _accessor(document, binary, primitive["attributes"]["NORMAL"]).astype(np.float64)
    indices = _accessor(document, binary, primitive["indices"]).astype(np.int64)
    expected, _, _ = lbs_reference.rest_vertices_joints_offsets(model, motion["betas"])
    assert positions.shape == (6890, 3)
    assert normals.shape == (6890, 3)
    assert np.abs(positions - expected).max() < 1e-6
    assert np.allclose(np.linalg.norm(normals, axis=1), 1.0, atol=1e-5)
    assert indices.shape == (3 * 13776,)
    assert indices.max() < 6890 and indices.min() >= 0
    assert np.array_equal(indices.reshape(-1, 3), model["faces"])


def test_skin_weights_and_inverse_bind_matrices(exported, model, motion):
    _, _, document, binary = exported
    primitive = _primitive(document)
    joints = _accessor(document, binary, primitive["attributes"]["JOINTS_0"]).astype(np.int64)
    weights = _accessor(document, binary, primitive["attributes"]["WEIGHTS_0"]).astype(np.float64)
    assert joints.shape == weights.shape == (6890, 4)
    assert joints.min() >= 0 and joints.max() < 52
    assert np.allclose(weights.sum(axis=1), 1.0, atol=1e-6)
    assert ((weights > 0).sum(axis=1) <= 4).all()

    _, joints_rest, _ = lbs_reference.rest_vertices_joints_offsets(model, motion["betas"])
    inverse_bind = _accessor(document, binary, document["skins"][0]["inverseBindMatrices"])
    assert inverse_bind.shape == (52, 4, 4)
    for joint in range(52):
        assert np.allclose(inverse_bind[joint][:3, :3], np.eye(3), atol=1e-6)
        assert np.allclose(inverse_bind[joint][:3, 3], -joints_rest[joint], atol=1e-6)
        assert np.allclose(inverse_bind[joint][3], [0.0, 0.0, 0.0, 1.0], atol=1e-6)


# ------------------------------------------------------------------- animation
def test_animation_timeline_and_rotations(exported, model, motion):
    _, stats, document, binary = exported
    frames = motion["poses"].shape[0]
    times = glb_reader.animation_times(document, binary)
    assert len(times) == frames
    assert times[0] == pytest.approx(0.0, abs=1e-7)
    assert times[-1] == pytest.approx((frames - 1) / 30.0, abs=1e-6)
    assert stats["duration_seconds"] == pytest.approx((frames - 1) / 30.0)
    input_accessor = document["accessors"][
        document["animations"][0]["samplers"][0]["input"]]
    assert input_accessor["min"] == [pytest.approx(times[0])]
    assert input_accessor["max"] == [pytest.approx(times[-1])]

    for node in range(1, 53):
        quats = _channel_value(document, binary, node, "rotation").astype(np.float64)
        assert quats.shape == (frames, 4)
        assert np.allclose(np.linalg.norm(quats, axis=1), 1.0, atol=1e-6)
        dots = np.sum(quats[1:] * quats[:-1], axis=1)
        assert (dots >= -1e-6).all(), f"quaternions for node {node} flip sign"


def test_root_translation_is_pelvis_rest_plus_trans(exported, model, motion):
    _, _, document, binary = exported
    _, joints, _ = lbs_reference.rest_vertices_joints_offsets(model, motion["betas"])
    track = _channel_value(document, binary, 1, "translation").astype(np.float64)
    expected = joints[0][None, :] + motion["trans"].astype(np.float64)
    assert track.shape == expected.shape
    assert np.abs(track - expected).max() < 1e-6


def test_skinning_matches_numpy_lbs_reference(exported, model, motion):
    _, _, document, binary = exported
    frames = motion["poses"].shape[0]
    reference = lbs_reference.reference_vertices(model, motion, [0, 1, frames - 1])
    for frame in sorted(reference):
        got = glb_reader.skinned_vertices(document, binary, frame)
        error = float(np.abs(got - reference[frame]).max())
        assert error < 1e-6, f"frame {frame}: max vertex error {error:.3e} m"


# --------------------------------------------------------------- reproducibility
def test_output_is_byte_identical_for_identical_input(model, motion):
    first, stats_a = build_glb(model, motion)
    second, stats_b = build_glb(model, motion)
    assert first == second
    assert stats_a == stats_b


def test_inplace_freezes_root_xz(model, motion):
    blob, stats = build_glb(model, motion, inplace=True)
    document, binary = glb_reader.parse_glb(blob)
    assert stats["inplace"] is True
    _, joints, _ = lbs_reference.rest_vertices_joints_offsets(model, motion["betas"])
    track = _channel_value(document, binary, 1, "translation").astype(np.float64)
    expected = joints[0][None, :] + motion["trans"].astype(np.float64)
    assert np.allclose(track[:, 0], expected[0, 0], atol=1e-6)
    assert np.allclose(track[:, 2], expected[0, 2], atol=1e-6)
    assert np.abs(track[:, 1] - expected[:, 1]).max() < 1e-6


def test_single_frame_motion_is_supported(model):
    """F == 1 is legal (research note §3.10): one keyframe, zero-length timeline."""
    blob, stats = build_glb(model, synthetic.synthetic_motion(frames=1))
    assert stats["frames"] == 1
    assert stats["duration_seconds"] == 0.0
    document, binary = glb_reader.parse_glb(blob)
    assert glb_reader.animation_times(document, binary).tolist() == [0.0]


def test_animation_name_and_node_prefix_override(model, motion):
    blob, _ = build_glb(model, motion, animation_name="take_01", node_prefix="Figure")
    document, _ = glb_reader.parse_glb(blob)
    assert document["animations"][0]["name"] == "take_01"
    assert document["nodes"][0]["name"] == "Figure"
    assert document["scenes"][0]["nodes"][1] == 53
    assert document["nodes"][53]["name"] == "Figure_body"
    assert document["skins"][0]["name"] == "Figure_skin"


# --------------------------------------------------------------------- weights
def test_six_influences_are_trimmed_when_loss_is_negligible(model_arrays, motion):
    weights = np.zeros_like(model_arrays["weights"])
    for vertex in range(len(weights)):
        main = np.array([0.40, 0.30, 0.20, 0.0993])
        main = main / main.sum() * (1.0 - 7e-4)
        weights[vertex, :4] = main
        weights[vertex, 4] = 0.0004
        weights[vertex, 5] = 0.0003
    arrays = dict(model_arrays, weights=weights)
    blob, stats = build_glb(validated_body_model(arrays, source="six"), motion)
    assert stats["max_influences"] == 6
    assert 0.0 < stats["dropped_weight_mass"] <= 1e-3
    document, binary = glb_reader.parse_glb(blob)
    primitive = _primitive(document)
    joint_ids = _accessor(document, binary, primitive["attributes"]["JOINTS_0"])
    values = _accessor(document, binary, primitive["attributes"]["WEIGHTS_0"])
    assert ((values > 0).sum(axis=1) <= 4).all()
    assert np.allclose(values.sum(axis=1), 1.0, atol=1e-6)
    assert set(np.unique(joint_ids)) <= set(range(52))


def test_excessive_weight_loss_is_rejected(model_arrays, motion):
    arrays = synthetic.synthetic_body_model(influences=6)
    with pytest.raises(SkinWeightsError) as info:
        build_glb(arrays, motion)
    assert info.value.code == "skin_weights_invalid"
    assert "drop" in str(info.value)


def test_eight_influences_with_real_model_loss_bound_are_accepted(model_arrays, motion):
    """Real SMPL-H has up to 8 influences and drops 6.407e-3 mass at vertex 1998."""
    weights = np.zeros_like(model_arrays["weights"])
    main = np.array([0.55, 0.30, 0.10, 0.0436])
    extra = 0.0064 / 4.0
    for vertex in range(len(weights)):
        weights[vertex, :4] = main
        weights[vertex, 4:8] = extra
    arrays = dict(model_arrays, weights=weights)
    assert 6.4e-3 > 1e-3
    assert DROPPED_WEIGHT_TOLERANCE == 1e-2
    blob, stats = build_glb(validated_body_model(arrays, source="real-like"), motion)
    assert stats["max_influences"] == 8
    assert stats["dropped_weight_mass"] == pytest.approx(0.0064, abs=1e-9)
    document, binary = glb_reader.parse_glb(blob)
    primitive = _primitive(document)
    values = _accessor(document, binary, primitive["attributes"]["WEIGHTS_0"])
    assert np.allclose(values.sum(axis=1), 1.0, atol=1e-6)
    assert ((values > 0).sum(axis=1) <= 4).all()


def test_zero_weight_padding_slots_use_joint_zero(model_arrays, motion):
    weights = np.zeros_like(model_arrays["weights"])
    weights[:, 1] = 0.75
    weights[:, 30] = 0.25
    arrays = dict(model_arrays, weights=weights)
    blob, _ = build_glb(validated_body_model(arrays, source="two"), motion)
    document, binary = glb_reader.parse_glb(blob)
    primitive = _primitive(document)
    joints = _accessor(document, binary, primitive["attributes"]["JOINTS_0"]).astype(np.int64)
    values = _accessor(document, binary, primitive["attributes"]["WEIGHTS_0"]).astype(np.float64)
    zero = values == 0.0
    assert zero.any()
    assert np.all(joints[zero] == 0)
    assert set(np.unique(joints[~zero])) == {1, 30}


# ---------------------------------------------------------------- error handling
def test_missing_body_model_has_stable_code(tmp_path):
    with pytest.raises(BodyModelMissingError) as info:
        load_body_model(tmp_path / "does-not-exist.npz")
    assert info.value.code == "body_model_missing"
    assert info.value.as_dict()["code"] == "body_model_missing"


@pytest.mark.parametrize("mutation, expected", [
    (lambda a: a.update(v_template=a["v_template"][:-10]), "v_template"),
    (lambda a: a.update(weights=a["weights"] * 0.5), "weights"),
    (lambda a: a.update(weights=-np.ones_like(a["weights"])), "weights"),
    (lambda a: a.update(f=np.array([[0, 1, 99999]], dtype=np.int32)), "faces"),
    (lambda a: a.update(kintree_table=np.zeros((2, 52), dtype=np.uint32)), "kintree"),
])
def test_invalid_body_models_are_rejected(model_arrays, mutation, expected):
    arrays = {key: np.array(value, copy=True) for key, value in model_arrays.items()}
    mutation(arrays)
    with pytest.raises(BodyModelInvalidError) as info:
        validated_body_model(arrays, source="broken")
    assert info.value.code == "body_model_invalid"


def test_non_smplh_joint_count_is_rejected(model_arrays, motion):
    arrays = {key: np.array(value, copy=True) for key, value in model_arrays.items()}
    arrays["J_regressor"] = arrays["J_regressor"][:24]
    weights = np.zeros((len(arrays["v_template"]), 24), dtype=np.float64)
    weights[:, 0] = 1.0
    arrays["weights"] = weights
    arrays["kintree_table"] = synthetic.kintree_table()[:, :24]
    with pytest.raises(UnsupportedJointCountError) as info:
        build_glb(arrays, motion)
    assert info.value.code == "unsupported_joint_count"


@pytest.mark.parametrize("mutation", [
    lambda m: m.update(poses=np.zeros((len(m["poses"]), 22 * 3), dtype=np.float32)),
    lambda m: m.update(trans=m["trans"][:-1]),
    lambda m: m.update(poses=np.where(
        np.arange(m["poses"].size).reshape(m["poses"].shape) == 3, np.nan, m["poses"])),
    lambda m: m.update(betas=np.zeros((6, 16), dtype=np.float32)),
    lambda m: m.update(num_frames=np.asarray(99)),
    lambda m: m.pop("poses"),
])
def test_invalid_motions_are_rejected(motion, mutation):
    payload = dict(motion)
    mutation(payload)
    with pytest.raises(MotionInvalidError) as info:
        build_glb(synthetic.synthetic_body_model(), payload)
    assert info.value.code == "motion_invalid"


def test_build_glb_accepts_raw_npz_arrays(model_arrays, motion):
    blob, stats = build_glb(model_arrays, motion)
    assert stats["frames"] == 6
    assert blob[:4] == b"glTF"


# ------------------------------------------------------------ body model loading
class _SparseLike:
    """Stand-in for a pickled scipy sparse matrix (no scipy dependency in CI)."""

    def __init__(self, array):
        self._array = array

    def toarray(self):
        return self._array


def test_load_body_model_from_npz_with_sparse_like_j_regressor(tmp_path, model_arrays):
    path = tmp_path / "model.npz"
    arrays = dict(model_arrays)
    arrays["J_regressor"] = np.array(_SparseLike(model_arrays["J_regressor"]), dtype=object)
    synthetic.write_npz(path, arrays)
    loaded = load_body_model(path)
    assert loaded["joint_count"] == 52
    assert loaded["parents"][0] == -1
    assert np.array_equal(loaded["parents"], synthetic.PARENTS)
    assert loaded["faces"].dtype == np.int32
    assert np.allclose(loaded["J_regressor"], model_arrays["J_regressor"])
    assert loaded["vertex_count"] == 6890


# -------------------------------------------------------------------------- CLI
def _write_fixture_npz(tmp_path, model_arrays, motion):
    model_path = tmp_path / "model.npz"
    motion_path = tmp_path / "motion.npz"
    synthetic.write_npz(model_path, model_arrays)
    synthetic.write_npz(motion_path, motion)
    return model_path, motion_path


def _run_cli(*args):
    return subprocess.run([sys.executable, "-m", "worker.glb.npz_to_glb", *map(str, args)],
                          cwd=ROOT, capture_output=True, text=True, timeout=120)


def test_cli_exports_deterministic_glb(tmp_path, model_arrays, motion):
    model_path, motion_path = _write_fixture_npz(tmp_path, model_arrays, motion)
    first, second = tmp_path / "a.glb", tmp_path / "b.glb"
    result = _run_cli("--npz", motion_path, "--model", model_path, "--out", first)
    assert result.returncode == 0, result.stderr
    stats = json.loads(result.stdout)
    assert stats["frames"] == 6 and stats["joints"] == 52
    assert stats["out"] == str(first)
    _run_cli("--npz", motion_path, "--model", model_path, "--out", second)
    inplace = json.loads(_run_cli("--npz", motion_path, "--model", model_path,
                                  "--out", tmp_path / "c.glb", "--inplace").stdout)
    assert inplace["inplace"] is True
    assert first.read_bytes() == second.read_bytes()
    assert not [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_cli_reports_errors_with_codes(tmp_path):
    result = _run_cli("--npz", tmp_path / "missing.npz", "--model",
                      tmp_path / "missing_model.npz", "--out", tmp_path / "x.glb")
    assert result.returncode == 1
    assert "body_model_missing" in result.stderr
    assert not (tmp_path / "x.glb").exists()


def test_cli_requires_arguments():
    result = subprocess.run([sys.executable, "-m", "worker.glb.npz_to_glb"],
                            cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert result.returncode == 2


# ------------------------------------------------------------ real demo motion
@pytest.mark.skipif(not DEMO_NPZ.is_file(), reason="vendored demo motion npz not present")
def test_export_of_repo_demo_motion():
    """The vendored 155-frame demo clip, exported with the synthetic body model."""
    demo = dict(np.load(DEMO_NPZ, allow_pickle=True))
    model = validated_body_model(synthetic.synthetic_body_model(), source="synthetic")
    blob, stats = build_glb(model, demo)
    assert stats["frames"] == 155
    assert stats["duration_seconds"] == pytest.approx(154 / 30.0)
    document, binary = glb_reader.parse_glb(blob)
    times = glb_reader.animation_times(document, binary)
    assert times[-1] == pytest.approx(154 / 30.0, abs=1e-6)
    reference = lbs_reference.reference_vertices(model, demo, [0, 77, 154])
    for frame in sorted(reference):
        error = float(np.abs(glb_reader.skinned_vertices(document, binary, frame)
                             - reference[frame]).max())
        assert error < 1e-6, f"demo frame {frame}: {error:.3e} m"


@pytest.mark.skipif(not REAL_MODEL.is_file(),
                    reason="real SMPL-H body model not provisioned under engine/")
def test_real_smplh_model_weights_export_cleanly():
    """Real-weight regression (ticket 12): 8 influences, bounded trim, zero padding."""
    if not DEMO_NPZ.is_file():
        pytest.skip("vendored demo motion npz not present")
    model = load_body_model(REAL_MODEL)
    demo = dict(np.load(DEMO_NPZ, allow_pickle=True))
    blob, stats = build_glb(model, demo)
    assert stats["vertices"] == 6890
    assert stats["max_influences"] <= 8
    assert 0.0 < stats["dropped_weight_mass"] <= DROPPED_WEIGHT_TOLERANCE
    document, binary = glb_reader.parse_glb(blob)
    primitive = _primitive(document)
    joints = _accessor(document, binary, primitive["attributes"]["JOINTS_0"]).astype(np.int64)
    values = _accessor(document, binary, primitive["attributes"]["WEIGHTS_0"]).astype(np.float64)
    assert np.allclose(values.sum(axis=1), 1.0, atol=1e-6)
    assert ((values > 0).sum(axis=1) <= 4).all()
    assert np.all(joints[values == 0.0] == 0)


# --------------------------------------------------------- optional validator
def _validator_resolvable() -> bool:
    if os.environ.get("GLTF_VALIDATOR_PATH"):
        candidate = Path(os.environ["GLTF_VALIDATOR_PATH"]) / "node_modules" / "gltf-validator"
        return candidate.exists()
    if not shutil.which("node"):
        return False
    result = subprocess.run(
        [shutil.which("node"), "-e",
         "require.resolve('gltf-validator', {paths: [process.argv[1]]})",
         str(VALIDATOR.parent)],
        capture_output=True, text=True)
    return result.returncode == 0


def test_khronos_gltf_validator(exported, tmp_path):
    """Optional: 0 errors / 0 warnings once ``npm install`` ran in tests/."""
    if not _validator_resolvable():
        pytest.skip("gltf-validator not installed; run `npm install` in tests/")
    blob, _, _, _ = exported
    target = tmp_path / "synthetic.glb"
    target.write_bytes(blob)
    result = subprocess.run([shutil.which("node"), str(VALIDATOR), str(target)],
                            capture_output=True, text=True, timeout=120,
                            env=dict(os.environ))
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout.splitlines()[0])
    assert report == {"errors": 0, "warnings": 0, "infos": 0, "hints": 0}, result.stdout
