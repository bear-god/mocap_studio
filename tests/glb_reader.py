"""Minimal, independent GLB reader for the exporter tests.

It intentionally shares no code with :mod:`worker.glb`: tests parse the bytes
that were actually written, rebuild node transforms from the JSON, sample the
animation at key frames, apply the glTF skinning equation and compare against
:mod:`tests.lbs_reference`.
"""

from __future__ import annotations

import json
import struct

import numpy as np

COMPONENT_DTYPES = {5120: "i1", 5121: "u1", 5122: "i2", 5123: "u2", 5125: "u4", 5126: "f4"}
TYPE_COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4,
                   "MAT2": 4, "MAT3": 9, "MAT4": 16}


def parse_glb(blob: bytes) -> tuple[dict, bytes]:
    """Validate the GLB container and return ``(json_document, binary_chunk)``."""
    if len(blob) < 28:
        raise ValueError(f"GLB too short: {len(blob)} bytes")
    magic, version, total = struct.unpack_from("<4sII", blob, 0)
    if magic != b"glTF":
        raise ValueError(f"bad magic {magic!r}")
    if version != 2:
        raise ValueError(f"bad version {version}")
    if total != len(blob):
        raise ValueError(f"header length {total} != actual {len(blob)}")
    chunks = []
    offset = 12
    while offset < len(blob):
        length, kind = struct.unpack_from("<I4s", blob, offset)
        offset += 8
        if length % 4:
            raise ValueError(f"chunk {kind!r} length {length} is not 4-byte aligned")
        chunks.append((kind, blob[offset:offset + length]))
        offset += length
    if offset != len(blob):
        raise ValueError("trailing bytes after last chunk")
    if [kind for kind, _ in chunks] != [b"JSON", b"BIN\0"]:
        raise ValueError(f"unexpected chunk layout: {[kind for kind, _ in chunks]}")
    document = json.loads(chunks[0][1].decode("utf-8"))
    binary = chunks[1][1]
    if document["buffers"][0]["byteLength"] != len(binary):
        raise ValueError("buffers[0].byteLength disagrees with the BIN chunk")
    return document, binary


def read_accessor(document: dict, binary: bytes, index: int) -> np.ndarray:
    """Decode an accessor, honouring ``byteOffset``/``byteStride``; MAT4 -> row-major."""
    accessor = document["accessors"][index]
    view = document["bufferViews"][accessor["bufferView"]]
    dtype = np.dtype("<" + COMPONENT_DTYPES[accessor["componentType"]])
    components = TYPE_COMPONENTS[accessor["type"]]
    count = accessor["count"]
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    stride = view.get("byteStride") or dtype.itemsize * components
    values = np.empty((count, components), dtype=dtype)
    for element in range(count):
        values[element] = np.frombuffer(
            binary, dtype=dtype, count=components, offset=start + element * stride)
    if accessor.get("normalized"):
        if dtype == np.dtype("u1"):
            values = values.astype(np.float64) / 255.0
        elif dtype == np.dtype("u2"):
            values = values.astype(np.float64) / 65535.0
        else:  # pragma: no cover - exporter never emits these
            raise NotImplementedError(f"normalized {dtype}")
    if accessor["type"] == "SCALAR":
        return values[:, 0]
    if accessor["type"] == "MAT4":
        return values.reshape(count, 4, 4).transpose(0, 2, 1)  # column-major -> row-major
    return values


def quaternion_matrix(quaternion: np.ndarray) -> np.ndarray:
    """``(x, y, z, w)`` -> 3x3 rotation matrix."""
    x, y, z, w = np.asarray(quaternion, dtype=np.float64) / np.linalg.norm(quaternion)
    return np.array([
        [1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w)],
        [2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w)],
        [2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y)],
    ])


def _node_matrix(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.asarray(node["matrix"], dtype=np.float64).reshape(4, 4).T
    matrix = np.eye(4)
    rotation = np.eye(4)
    if "rotation" in node:
        rotation[:3, :3] = quaternion_matrix(node["rotation"])
    scale = np.eye(4)
    scale[0, 0], scale[1, 1], scale[2, 2] = node.get("scale", (1.0, 1.0, 1.0))
    translation = np.eye(4)
    translation[:3, 3] = node.get("translation", (0.0, 0.0, 0.0))
    return translation @ rotation @ scale


def animation_times(document: dict, binary: bytes) -> np.ndarray:
    """Sampler input times of the single animation (all samplers must share them)."""
    animation = document["animations"][0]
    per_sampler = [read_accessor(document, binary, sampler["input"])
                   for sampler in animation["samplers"]]
    first = per_sampler[0]
    for times in per_sampler[1:]:
        if not np.array_equal(times, first):
            raise ValueError("animation samplers do not share one keyframe timeline")
    return first


def animated_node_values(document: dict, binary: bytes, frame: int) -> dict[int, dict[str, np.ndarray]]:
    """``{node: {path: value}}`` for one keyframe index of the single animation."""
    animation = document["animations"][0]
    values: dict[int, dict[str, np.ndarray]] = {}
    for channel in animation["channels"]:
        sampler = animation["samplers"][channel["sampler"]]
        output = read_accessor(document, binary, sampler["output"])
        if frame >= len(output):
            raise IndexError(f"frame {frame} outside {len(output)} keys")
        target = channel["target"]
        values.setdefault(target["node"], {})[target["path"]] = output[frame]
    return values


def node_world_matrices(document: dict, binary: bytes, frame: int) -> dict[int, np.ndarray]:
    """World-space matrix of every node at one animation keyframe."""
    animated = animated_node_values(document, binary, frame)
    local = {}
    for node_index, node in enumerate(document["nodes"]):
        local[node_index] = _node_matrix(node)
        overrides = animated.get(node_index, {})
        if "rotation" in overrides:
            rotation = np.eye(4)
            rotation[:3, :3] = quaternion_matrix(overrides["rotation"])
            local[node_index][:3, :3] = rotation[:3, :3]
        if "translation" in overrides:
            local[node_index][:3, 3] = overrides["translation"]
    parents: dict[int, int] = {}
    for node_index, node in enumerate(document["nodes"]):
        for child in node.get("children", []):
            parents[child] = node_index
    worlds: dict[int, np.ndarray] = {}

    def world(index: int) -> np.ndarray:
        if index not in worlds:
            worlds[index] = (local[index] if index not in parents
                             else world(parents[index]) @ local[index])
        return worlds[index]

    for node_index in range(len(document["nodes"])):
        world(node_index)
    return worlds


def mesh_node(document: dict) -> dict:
    """The single skinned mesh node."""
    nodes = [node for node in document["nodes"] if "mesh" in node and "skin" in node]
    if len(nodes) != 1:
        raise ValueError(f"expected exactly one skinned mesh node, found {len(nodes)}")
    return nodes[0]


def skinned_vertices(document: dict, binary: bytes, frame: int) -> np.ndarray:
    """Evaluate the glTF skinning equation from the file's own data (float64)."""
    node = mesh_node(document)
    primitive = document["meshes"][node["mesh"]]["primitives"][0]
    attributes = primitive["attributes"]
    positions = read_accessor(document, binary, attributes["POSITION"]).astype(np.float64)
    joints = read_accessor(document, binary, attributes["JOINTS_0"]).astype(np.int64)
    weights = read_accessor(document, binary, attributes["WEIGHTS_0"]).astype(np.float64)
    skin = document["skins"][node["skin"]]
    inverse_bind = read_accessor(document, binary, skin["inverseBindMatrices"]).astype(np.float64)
    worlds = node_world_matrices(document, binary, frame)
    joint_matrices = np.stack([
        worlds[joint_node] @ inverse_bind[slot]
        for slot, joint_node in enumerate(skin["joints"])
    ])
    homogeneous = np.concatenate([positions, np.ones((len(positions), 1))], axis=1)
    result = np.zeros((len(positions), 3), dtype=np.float64)
    for influence in range(weights.shape[1]):
        transform = joint_matrices[joints[:, influence]]
        result += weights[:, influence:influence + 1] * np.einsum(
            "vij,vj->vi", transform, homogeneous)[:, :3]
    return result
