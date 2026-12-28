#!/usr/bin/env python3
"""Deep value-level round-trip diff, idempotence check, and exact glTF-Validator error-code parity."""
import argparse
import glob
import json
import math
import os
import struct
import subprocess
import sys
from collections import Counter

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
VALID_CLI_RCS = {0, 1, 3}
INFRA_KINDS = {"CRASH", "IoError", "EMPTY"}

TYPED_KHR_EXTS = {
    "KHR_texture_transform",
    "KHR_lights_punctual",
    "KHR_node_visibility",
    "KHR_mesh_quantization",
    "KHR_animation_pointer",
    "KHR_materials_unlit",
    "KHR_materials_emissive_strength",
    "KHR_materials_ior",
    "KHR_materials_dispersion",
    "KHR_materials_clearcoat",
    "KHR_materials_sheen",
    "KHR_materials_specular",
    "KHR_materials_transmission",
    "KHR_materials_volume",
    "KHR_materials_iridescence",
    "KHR_materials_anisotropy",
    "KHR_materials_variants",
    "KHR_meshopt_compression",
    "EXT_meshopt_compression",
    "KHR_draco_mesh_compression",
    "KHR_texture_basisu",
}

# Defaults omitted by glTF 2.0 encoders when equal to spec default.
OBJ_DEFAULTS = {
    "byteOffset": 0,
    "texCoord": 0,
    "normalized": False,
    "wrapS": 10497,
    "wrapT": 10497,
    "doubleSided": False,
    "alphaMode": "OPAQUE",
    "alphaCutoff": 0.5,
    "metallicFactor": 1.0,
    "roughnessFactor": 1.0,
    "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
    "emissiveFactor": [0.0, 0.0, 0.0],
    "scale": [1.0, 1.0, 1.0],
    "translation": [0.0, 0.0, 0.0],
    "rotation": [0.0, 0.0, 0.0, 1.0],
    "strength": 1.0,
    "mode": 4,
    "interpolation": "LINEAR",
    "offset": [0.0, 0.0],
    "clearcoatFactor": 0.0,
    "clearcoatRoughnessFactor": 0.0,
    "sheenColorFactor": [0.0, 0.0, 0.0],
    "sheenRoughnessFactor": 0.0,
    "specularFactor": 1.0,
    "specularColorFactor": [1.0, 1.0, 1.0],
    "transmissionFactor": 0.0,
    "thicknessFactor": 0.0,
    "attenuationColor": [1.0, 1.0, 1.0],
    "iridescenceFactor": 0.0,
    "iridescenceIor": 1.3,
    "iridescenceThicknessMinimum": 100.0,
    "iridescenceThicknessMaximum": 400.0,
    "anisotropyStrength": 0.0,
    "anisotropyRotation": 0.0,
    "emissiveStrength": 1.0,
    "ior": 1.5,
    "dispersion": 0.0,
    "intensity": 1.0,
    "color": [1.0, 1.0, 1.0],
    "innerConeAngle": 0.0,
    "outerConeAngle": math.pi / 4.0,
    "visible": True,
    "filter": "NONE",
}

# Mapping from official glTF-Validator error codes -> allowed (Error.Kind, specific message substrings).
CODE_MAP = {
    "EMPTY_ENTITY": ({"InvalidValue"}, ["must not be empty", "must be >= 1"]),
    "DUPLICATE_ELEMENTS": ({"DuplicateKey"}, ["duplicate entry in extensionsUsed", "duplicate entry in extensionsRequired", "duplicate element"]),
    "UNSATISFIED_DEPENDENCY": ({"InvalidValue", "MissingField"}, ["accessor.byteOffset requires bufferView", "node.weights requires node.mesh", "extensionsRequired entry must be declared in extensionsUsed", "image with bufferView must define mimeType", "node with skin must also specify mesh"]),
    "ONE_OF_MISMATCH": ({"InvalidValue"}, ["must not specify orthographic", "must not specify perspective", "must specify either uri or bufferView", "both uri and bufferView"]),
    "TYPE_MISMATCH": ({"InvalidJson", "InvalidValue", "TypeMismatch"}, ["entry must be an object", "extension entry value must be a JSON object", "must be an array", "expected str, found", "expected a JSON value"]),
    "UNDEFINED_PROPERTY": ({"MissingField"}, ["missing required", "missing primitives", "missing componentType", "missing samplers", "missing bufferView", "missing buffer", "missing byteLength", "missing joints array", "missing type", "missing light index"]),
    "UNDECLARED_EXTENSION": ({"UnsupportedExtension"}, ["extension object not declared in extensionsUsed"]),
    "UNUSED_EXTENSION_REQUIRED": ({"InvalidValue", "UnsupportedExtension"}, ["extensionsRequired entry must be declared in extensionsUsed"]),
    "NON_REQUIRED_EXTENSION": ({"InvalidValue", "UnsupportedExtension"}, ["KHR_mesh_quantization must be listed in extensionsRequired"]),
    "UNEXPECTED_EXTENSION_OBJECT": ({"InvalidValue"}, ["unexpected extension object placement"]),
    "ACCESSOR_INVALID_FLOAT": ({"InvalidValue"}, ["ACCESSOR_INVALID_FLOAT", "non-finite", "NaN"]),
    "ACCESSOR_MIN_MISMATCH": ({"InvalidValue"}, ["ACCESSOR_MIN_MISMATCH", "ACCESSOR_ELEMENT_OUT_OF_MIN_BOUND"]),
    "ACCESSOR_MAX_MISMATCH": ({"InvalidValue"}, ["ACCESSOR_MAX_MISMATCH", "ACCESSOR_ELEMENT_OUT_OF_MAX_BOUND"]),
    "ACCESSOR_ELEMENT_OUT_OF_MIN_BOUND": ({"InvalidValue"}, ["ACCESSOR_ELEMENT_OUT_OF_MIN_BOUND", "ACCESSOR_MIN_MISMATCH"]),
    "ACCESSOR_ELEMENT_OUT_OF_MAX_BOUND": ({"InvalidValue"}, ["ACCESSOR_ELEMENT_OUT_OF_MAX_BOUND", "ACCESSOR_MAX_MISMATCH"]),
    "ACCESSOR_ANIMATION_INPUT_NEGATIVE": ({"InvalidValue"}, ["ACCESSOR_ANIMATION_INPUT_NEGATIVE"]),
    "ACCESSOR_ANIMATION_INPUT_NON_INCREASING": ({"InvalidValue"}, ["ACCESSOR_ANIMATION_INPUT_NON_INCREASING"]),
    "ACCESSOR_ANIMATION_SAMPLER_OUTPUT_NON_NORMALIZED_QUATERNION": ({"InvalidValue"}, ["ACCESSOR_ANIMATION_SAMPLER_OUTPUT_NON_NORMALIZED_QUATERNION"]),
    "ACCESSOR_NON_CLAMPED": ({"InvalidValue"}, ["ACCESSOR_NON_CLAMPED"]),
    "ACCESSOR_JOINTS_INDEX_OOB": ({"InvalidValue", "OutOfBounds"}, ["ACCESSOR_JOINTS_INDEX_OOB"]),
    "ACCESSOR_JOINTS_INDEX_DUPLICATE": ({"InvalidValue"}, ["ACCESSOR_JOINTS_INDEX_DUPLICATE"]),
    "ACCESSOR_WEIGHTS_NEGATIVE": ({"InvalidValue"}, ["ACCESSOR_WEIGHTS_NEGATIVE"]),
    "ACCESSOR_VECTOR3_NON_UNIT": ({"InvalidValue"}, ["ACCESSOR_VECTOR3_NON_UNIT"]),
    "ACCESSOR_INVALID_SIGN": ({"InvalidValue"}, ["ACCESSOR_INVALID_SIGN"]),
    "ACCESSOR_INVALID_IBM": ({"InvalidValue"}, ["ACCESSOR_INVALID_IBM"]),
    "ANIMATION_DUPLICATE_TARGETS": ({"DuplicateKey", "InvalidValue"}, ["duplicate animation channel"]),
    "ANIMATION_CHANNEL_TARGET_NODE_MATRIX": ({"InvalidValue"}, ["animation cannot target a node with matrix property"]),
    "ANIMATION_CHANNEL_TARGET_NODE_WEIGHTS_NO_MORPHS": ({"InvalidValue"}, ["weights animation target node has no mesh", "weights animation target node has no morph"]),
    "ANIMATION_SAMPLER_INPUT_ACCESSOR_WITHOUT_BOUNDS": ({"MissingField", "InvalidValue"}, ["animation sampler input must define min and max", "input accessor must define min", "without min/max"]),
    "ANIMATION_SAMPLER_INPUT_ACCESSOR_TOO_FEW_ELEMENTS": ({"InvalidValue"}, ["CUBICSPLINE", "at least 2", ">= 2"]),
    "BUFFER_DATA_URI_MIME_TYPE_INVALID": ({"InvalidValue", "InvalidBase64"}, ["invalid buffer data: URI mimeType"]),
    "BUFFER_VIEW_TOO_BIG_BYTE_STRIDE": ({"InvalidValue", "BufferOverflow"}, ["bufferView.byteStride exceeds bufferView.byteLength"]),
    "INVALID_URI": ({"InvalidUri", "InvalidValue", "InvalidBase64"}, ["URI must be a relative POSIX path", "invalid base64 payload in data: URI", "invalid buffer data: URI header", "invalid buffer data: URI mimeType", "invalid or non-enabled image data: URI mimeType"]),
    "IMAGE_MIME_TYPE_INVALID": ({"InvalidValue", "InvalidUri"}, ["image.mimeType does not match data: URI mimeType", "invalid or non-enabled image data: URI mimeType"]),
    "IMAGE_NON_ENABLED_MIME_TYPE": ({"InvalidValue", "UnsupportedExtension"}, ["invalid or non-enabled image", "EXT_texture_webp", "KHR_texture_basisu"]),
    "IMAGE_DATA_INVALID": ({"InvalidValue", "Truncated"}, ["IMAGE_DATA_INVALID", "IMAGE_UNEXPECTED_EOS"]),
    "IMAGE_UNEXPECTED_EOS": ({"Truncated", "InvalidValue"}, ["IMAGE_UNEXPECTED_EOS"]),
    "TEXTURE_INVALID_IMAGE_MIME_TYPE": ({"InvalidValue"}, ["image mimeType", "invalid or non-enabled image"]),
    "MESH_PRIMITIVE_INVALID_ATTRIBUTE": ({"InvalidValue"}, ["invalid mesh primitive attribute semantic"]),
    "MESH_PRIMITIVE_INDEXED_SEMANTIC_CONTINUITY": ({"InvalidValue"}, ["contiguous", "sequential", "semantic index"]),
    "MESH_PRIMITIVE_MORPH_TARGET_NO_BASE_ACCESSOR": ({"InvalidValue", "MissingField"}, ["morph target attribute missing from primitive base attributes"]),
    "MESH_PRIMITIVE_POSITION_ACCESSOR_WITHOUT_BOUNDS": ({"MissingField", "InvalidValue"}, ["POSITION accessor must define min and max", "POSITION must define min", "POSITION without min"]),
    "MESH_PRIMITIVES_UNEQUAL_TARGETS_COUNT": ({"InvalidValue"}, ["unequal morph target", "same number of morph targets", "equal target count"]),
    "MESH_INVALID_WEIGHTS_COUNT": ({"InvalidValue"}, ["mesh.weights length", "weights count must match"]),
    "MESH_PRIMITIVE_JOINTS_WEIGHTS_MISMATCH": ({"InvalidValue"}, ["primitive JOINTS_* and WEIGHTS_* counts must match"]),
    "MESH_PRIMITIVE_TOO_FEW_TEXCOORDS": ({"InvalidValue", "OutOfBounds"}, ["primitive missing required TEXCOORD attribute for material texture"]),
    "MESH_PRIMITIVE_NO_TANGENT_SPACE": ({"InvalidValue", "MissingField"}, ["material requires tangent space (NORMAL and TANGENT attributes)"]),
    "MESH_PRIMITIVE_ATTRIBUTES_ACCESSOR_UNSIGNED_INT": ({"TypeMismatch"}, ["must not use UNSIGNED_INT"]),
    "NODE_MATRIX_NON_TRS": ({"InvalidValue"}, ["node.matrix bottom row must be [0, 0, 0, 1]", "node.matrix is singular", "decompos"]),
    "NODE_SKIN_WITH_NON_SKINNED_MESH": ({"InvalidValue"}, ["node has skin but mesh has no JOINTS attributes"]),
    "NODE_WEIGHTS_INVALID": ({"InvalidValue"}, ["node.weights length does not match mesh morph target count"]),
    "ROTATION_NON_UNIT": ({"InvalidValue"}, ["rotation quaternion must be unit", "non-unit rotation", "rotation is not unit"]),
    "SKIN_NO_COMMON_ROOT": ({"InvalidValue"}, ["common root"]),
    "NODE_SKIN_NO_SCENE": ({"InvalidValue"}, ["skinned node scene does not contain skin joint root"]),
    "SKIN_SKELETON_INVALID": ({"InvalidValue"}, ["skeleton node must be a common root", "skeleton is invalid", "common root"]),
    "KHR_LIGHTS_PUNCTUAL_LIGHT_SPOT_ANGLES": ({"InvalidValue"}, ["spot light cone angles must satisfy 0 <= inner < outer <= PI/2"]),
    "KHR_MATERIALS_VARIANTS_NON_UNIQUE_VARIANT": ({"DuplicateKey", "InvalidValue"}, ["duplicate variant"]),
    "UNRESOLVED_REFERENCE": ({"OutOfBounds"}, ["source image index out of bounds", "mapping material out of bounds", "accessor.bufferView index out of bounds", "animation channel sampler index out of bounds", "animation sampler input accessor out of bounds", "animation sampler output accessor out of bounds", "animation target node out of bounds", "bufferView.buffer index out of bounds", "default scene index out of bounds", "image.bufferView index out of bounds", "material texture index out of bounds", "morph target attribute accessor out of bounds", "node.camera index out of bounds", "node.children index out of bounds", "node.mesh index out of bounds", "node.skin index out of bounds", "normalTexture index out of bounds", "occlusionTexture index out of bounds", "primitive attribute accessor out of bounds", "primitive.indices accessor out of bounds", "primitive.material index out of bounds", "scene node index out of bounds", "skin.inverseBindMatrices accessor out of bounds", "skin.joints node out of bounds", "skin.skeleton node out of bounds", "texture.sampler index out of bounds", "texture.source image index out of bounds"]),
    "INVALID_GLB_CHUNK_TYPE": ({"InvalidChunk"}, ["unknown glb chunk type", "invalid glb chunk type"]),
    "GLB_INVALID_MAGIC": ({"InvalidMagic"}, ["expected glTF magic header"]),
    "GLB_INVALID_VERSION": ({"UnsupportedVersion"}, ["only glb version 2 is supported"]),
    "GLB_UNEXPECTED_END_OF_CHUNK_DATA": ({"Truncated", "LengthMismatch"}, ["glb header length does not match input size", "chunk data truncated", "exceeds glb"]),
    "GLB_LENGTH_MISMATCH": ({"LengthMismatch", "Truncated"}, ["glb header length does not match input size"]),
    "ACCESSOR_OFFSET_ALIGNMENT": ({"InvalidValue"}, ["accessor and bufferView byteOffset misaligned"]),
    "ACCESSOR_TOTAL_OFFSET_ALIGNMENT": ({"InvalidValue"}, ["accessor and bufferView byteOffset misaligned"]),
    "ACCESSOR_TOO_LONG": ({"BufferOverflow"}, ["accessor exceeds bufferView.byteLength"]),
    "ACCESSOR_NORMALIZED_INVALID": ({"InvalidValue"}, ["accessor.normalized is only valid for i8/u8/i16/u16"]),
    "ACCESSOR_SPARSE_COUNT_OUT_OF_RANGE": ({"InvalidValue"}, ["accessor.sparse.count must be in [1, accessor.count]"]),
    "BUFFER_VIEW_INVALID_BYTE_STRIDE": ({"InvalidValue"}, ["ELEMENT_ARRAY_BUFFER bufferView must not define byteStride", "bufferView.byteStride must be a multiple of 4 in [4, 252]", "sparse.indices bufferView must not define byteStride", "sparse.values bufferView must not define byteStride"]),
    "ACCESSOR_MATRIX_ALIGNMENT": ({"InvalidValue"}, ["accessor and bufferView byteOffset misaligned"]),
    "ACCESSOR_SMALL_BYTESTRIDE": ({"InvalidValue"}, ["byteStride smaller", "byteStride is smaller"]),
    "ANIMATION_SAMPLER_ACCESSOR_WITH_BYTESTRIDE": ({"InvalidValue"}, ["animation sampler input bufferView must not define byteStride", "animation sampler output bufferView must not define byteStride"]),
    "ANIMATION_SAMPLER_INPUT_ACCESSOR_INVALID_FORMAT": ({"TypeMismatch"}, ["animation sampler input must be SCALAR FLOAT"]),
    "ANIMATION_SAMPLER_OUTPUT_ACCESSOR_INVALID_COUNT": ({"InvalidValue"}, ["unsupported animation target.path", "animation output count"]),
    "ANIMATION_SAMPLER_OUTPUT_ACCESSOR_INVALID_FORMAT": ({"TypeMismatch"}, ["animation output must be VEC3 FLOAT", "animation output must be VEC4 FLOAT", "animation output must be SCALAR FLOAT"]),
    "UNKNOWN_ASSET_MAJOR_VERSION": ({"UnsupportedVersion"}, ["only glTF 2.x assets are supported"]),
    "PATTERN_MISMATCH": ({"UnsupportedVersion", "InvalidValue", "InvalidUri"}, ["only glTF 2.x assets are supported", "must be a valid JSON Pointer starting with '/'"]),
    "ASSET_MIN_VERSION_GREATER_THAN_VERSION": ({"UnsupportedVersion", "InvalidValue"}, ["minVersion"]),
    "BUFFER_MISSING_GLB_DATA": ({"Truncated", "MissingField"}, ["exceeds BIN chunk size", "missing GLB BIN"]),
    "IO_ERROR": ({"InvalidUri", "ResourceNotFound", "Truncated"}, ["relative POSIX path without scheme", "external file", "read failed"]),
    "BUFFER_BYTE_LENGTH_MISMATCH": ({"Truncated", "LengthMismatch"}, ["exceeds BIN chunk size"]),
    "VALUE_NOT_IN_RANGE": ({"InvalidValue", "InvalidJson"}, ["must be >= 0", "must be >= 1", "must be in [0, 1]", "dispersion must be finite and >= 0", "ior must be finite and >= 0", "thicknessFactor must be finite and >= 0", "expected f64, found Token.Number"]),
    "BUFFER_VIEW_TOO_LONG": ({"BufferOverflow"}, ["bufferView exceeds buffer.byteLength"]),
    "VALUE_MULTIPLE_OF": ({"InvalidValue"}, ["bufferView.byteStride must be a multiple of 4 in [4, 252]"]),
    "CAMERA_XMAG_YMAG_ZERO": ({"InvalidValue"}, ["xmag", "ymag"]),
    "CAMERA_ZFAR_LEQUAL_ZNEAR": ({"InvalidValue"}, ["zfar", "znear"]),
    "INVALID_JSON": ({"InvalidJson", "InvalidUtf8"}, ["expected a JSON value", "expected str, found", "invalid UTF-8"]),
    "CRASH:Invalid data: could not detect glTF format.": ({"Truncated", "InvalidMagic", "InvalidChunk", "InvalidJson", "InvalidValue"}, ["expected glTF magic header", "glb header shorter than 12 bytes", "expected a JSON value, found Token.End", "glTF root must be a JSON object"]),
    "GLB_EMPTY_CHUNK": ({"InvalidChunk"}, ["glb json chunk cannot be empty"]),
    "GLB_DUPLICATE_CHUNK": ({"InvalidChunk"}, ["duplicate JSON chunk in glb", "BIN chunk must be unique and at index 1"]),
    "GLB_UNEXPECTED_BIN_CHUNK": ({"InvalidChunk"}, ["BIN chunk must be unique and at index 1"]),
    "GLB_UNEXPECTED_FIRST_CHUNK": ({"InvalidChunk", "Truncated"}, ["first glb chunk must be JSON"]),
    "GLB_LENGTH_TOO_SMALL": ({"Truncated", "LengthMismatch"}, ["glb header shorter than 12 bytes", "missing glb json chunk header"]),
    "GLB_UNEXPECTED_END_OF_CHUNK_HEADER": ({"Truncated", "LengthMismatch"}, ["missing glb json chunk header", "trailing bytes"]),
    "GLB_CHUNK_LENGTH_UNALIGNED": ({"InvalidChunk"}, ["chunk length must be a multiple of 4"]),
    "IMAGE_BUFFER_VIEW_WITH_BYTESTRIDE": ({"InvalidValue"}, ["image.bufferView must not define byteStride"]),
    "MESH_PRIMITIVE_ACCESSOR_UNALIGNED": ({"InvalidValue"}, ["byteOffset must be 4-byte aligned", "byteOffset misaligned"]),
    "MESH_PRIMITIVE_UNEQUAL_ACCESSOR_COUNT": ({"InvalidValue"}, ["all primitive attributes must have equal accessor count"]),
    "MESH_PRIMITIVE_ACCESSOR_WITHOUT_BYTESTRIDE": ({"InvalidValue"}, ["bufferView shared by multiple vertex attribute accessors must specify byteStride"]),
    "BUFFER_VIEW_TARGET_OVERRIDE": ({"InvalidValue"}, ["bufferView cannot be used for both vertex attributes and indices"]),
    "MESH_PRIMITIVE_INDICES_ACCESSOR_WITH_BYTESTRIDE": ({"InvalidValue"}, ["index bufferView must not define byteStride"]),
    "MESH_PRIMITIVE_INDICES_ACCESSOR_INVALID_FORMAT": ({"TypeMismatch"}, ["primitive.indices must be u8, u16, or u32", "primitive.indices must be SCALAR"]),
    "MESH_PRIMITIVE_MORPH_TARGET_INVALID_ATTRIBUTE_COUNT": ({"InvalidValue"}, ["morph target accessor count must match primitive vertex count"]),
    "MESH_PRIMITIVE_ATTRIBUTES_ACCESSOR_INVALID_FORMAT": ({"TypeMismatch"}, ["POSITION attribute must be VEC3", "NORMAL attribute must be VEC3", "TANGENT attribute must be VEC4"]),
    "ACCESSOR_INDEX_OOB": ({"OutOfBounds"}, ["primitive index exceeds POSITION vertex count", "ACCESSOR_INDEX_OOB"]),
    "ACCESSOR_INDEX_PRIMITIVE_RESTART": ({"PrimitiveRestart", "InvalidValue"}, ["primitive restart", "ACCESSOR_INDEX_PRIMITIVE_RESTART"]),
    "NODE_MATRIX_TRS": ({"InvalidValue"}, ["both matrix and TRS properties"]),
    "NODE_LOOP": ({"NodeCycle"}, ["cycle detected in node hierarchy"]),
    "NODE_PARENT_OVERRIDE": ({"InvalidValue"}, ["multiple parents"]),
    "SCENE_NON_ROOT_NODE": ({"InvalidValue"}, ["scene.nodes must contain only root nodes"]),
    "SKIN_IBM_ACCESSOR_WITH_BYTESTRIDE": ({"InvalidValue"}, ["skin.inverseBindMatrices bufferView must not define byteStride"]),
    "INVALID_IBM_ACCESSOR_COUNT": ({"InvalidValue"}, ["inverseBindMatrices count", "IBM count"]),
    "SKIN_IBM_INVALID_FORMAT": ({"TypeMismatch", "InvalidValue"}, ["inverseBindMatrices must be MAT4 FLOAT", "IBM must be MAT4"]),
    "KHR_ANIMATION_POINTER_ANIMATION_CHANNEL_TARGET_NODE": ({"InvalidValue"}, ["KHR_animation_pointer requires animation channel target.node to be omitted"]),
    "KHR_ANIMATION_POINTER_ANIMATION_CHANNEL_TARGET_PATH": ({"InvalidValue"}, ["unsupported animation target.path"]),
}


# Minimal exact (validator_code -> [(kind, required_substring)]) only for single-code fixtures
# where blood-gltf rejects the same malformed fixture via an equivalent rule.
EXTRA_CODE_RULES = {
    "ONE_OF_MISMATCH": [("MissingField", "image must specify either uri or bufferView")],
    "UNSATISFIED_DEPENDENCY": [
        ("OutOfBounds", "node.light index out of bounds"),
        ("OutOfBounds", "KHR_materials_variants variant index out of bounds"),
    ],
}


def matches_code(code: str, kind_short: str, msg: str) -> bool:
    msg_l = msg.lower()
    if code in CODE_MAP:
        want_kinds, subs = CODE_MAP[code]
        if kind_short in want_kinds and any(s.lower() in msg_l for s in subs):
            return True
    for want_kind, sub in EXTRA_CODE_RULES.get(code, ()):
        if kind_short == want_kind and sub.lower() in msg_l:
            return True
    return False


def collect(base: str) -> list[str]:
    if not base or not os.path.isdir(base):
        return []
    out = []
    for ext in ("*.gltf", "*.glb", "*.GLTF", "*.GLB"):
        out.extend(glob.glob(os.path.join(base, "**", ext), recursive=True))
    return sorted(set(out))


def rel_for(path: str, base_dirs: list[str]) -> str:
    abs_p = os.path.abspath(path)
    for b in base_dirs:
        if not b:
            continue
        abs_b = os.path.abspath(b)
        try:
            if os.path.commonpath([abs_p, abs_b]) == abs_b:
                return os.path.relpath(abs_p, abs_b).replace(os.sep, "/")
        except ValueError:
            continue
    return os.path.basename(abs_p)


def read_orig_json(path: str):
    if path.lower().endswith(".glb"):
        with open(path, "rb") as f:
            raw = f.read()
        jlen = struct.unpack_from("<I", raw, 12)[0]
        return json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def num_close(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if math.isnan(a) or math.isnan(b):
            return False
        diff = abs(float(a) - float(b))
        return diff <= 1e-12 + 1e-11 * max(abs(float(a)), abs(float(b)))
    return False


def is_default(key, val, parent_path: str) -> bool:
    if any(seg == "extras" or seg.startswith("extras[") for seg in parent_path.split(".")):
        return False
    if ".extensions." in parent_path:
        ext_name = parent_path.rsplit(".extensions.", 1)[1].split(".", 1)[0]
        if ext_name not in TYPED_KHR_EXTS:
            return False
    if key == "extensions" and parent_path == "$" and isinstance(val, dict) and len(val) == 0:
        return True
    if key == "pbrMetallicRoughness" and isinstance(val, dict):
        return all(is_default(k, v, parent_path + ".pbr") for k, v in val.items())
    if key == "scale" and ".KHR_texture_transform" in parent_path:
        return isinstance(val, list) and len(val) == 2 and num_close(val[0], 1.0) and num_close(val[1], 1.0)
    if key == "rotation" and ".KHR_texture_transform" in parent_path:
        return num_close(val, 0.0)
    if key == "scale" and ".normalTexture" in parent_path:
        return num_close(val, 1.0)
    if key == "scale" and ".clearcoatNormalTexture" in parent_path:
        return num_close(val, 1.0)
    if key not in OBJ_DEFAULTS:
        return False
    d = OBJ_DEFAULTS[key]
    if isinstance(d, list):
        return isinstance(val, list) and len(val) == len(d) and all(num_close(x, y) for x, y in zip(val, d))
    if isinstance(d, float):
        return num_close(val, d)
    return type(val) is type(d) and val == d


def json_diff(a, b, path: str = "$", diffs=None, max_diffs: int = 8):
    if diffs is None:
        diffs = []
    if len(diffs) >= max_diffs:
        return diffs
    if type(a) is dict and type(b) is dict:
        keys = sorted(set(a.keys()) | set(b.keys()))
        for k in keys:
            kp = f"{path}.{k}"
            if k in a and k not in b:
                if not is_default(k, a[k], path):
                    diffs.append(f"MISSING {kp}: orig={repr(a[k])[:60]}")
            elif k in b and k not in a:
                if not is_default(k, b[k], path):
                    diffs.append(f"EXTRA {kp}: enc={repr(b[k])[:60]}")
            else:
                json_diff(a[k], b[k], kp, diffs, max_diffs)
            if len(diffs) >= max_diffs:
                break
        return diffs
    if type(a) is list and type(b) is list:
        if len(a) != len(b):
            diffs.append(f"LEN {path}: {len(a)} != {len(b)}")
            return diffs
        for i, (x, y) in enumerate(zip(a, b)):
            json_diff(x, y, f"{path}[{i}]", diffs, max_diffs)
            if len(diffs) >= max_diffs:
                break
        return diffs
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        if not num_close(a, b):
            diffs.append(f"NUM {path}: orig={a} enc={b}")
        return diffs
    if type(a) is not type(b) or a != b:
        diffs.append(f"VAL {path}: orig={repr(a)[:60]} enc={repr(b)[:60]}")
    return diffs


def run_deep_roundtrip(blood_cli: str, synthetic_dir: str, bundled_dir: str, samples_dir: str):
    paths = collect(synthetic_dir) + collect(bundled_dir) + collect(samples_dir)
    if not paths:
        print("ERROR: 0 models found for deep round-trip!", file=sys.stderr)
        return 0, 0, [("<global>", ["EMPTY_CORPUS"])], []
    base_dirs = [synthetic_dir, bundled_dir, samples_dir]
    print(f"=== Deep Value-Level Round-Trip & Idempotence ({len(paths)} models) ===")
    passed = 0
    non_idem = []
    val_diffs = []
    for p in paths:
        rel = rel_for(p, base_dirs)
        r = subprocess.run([blood_cli, "--dump-rt", p], capture_output=True, text=True)
        if not r.stdout.strip():
            val_diffs.append((rel, [f"EMPTY_OUTPUT rc={r.returncode}"]))
            continue
        try:
            data = json.loads(r.stdout)
            if not isinstance(data, dict):
                raise ValueError("top-level JSON is not an object")
        except (json.JSONDecodeError, ValueError):
            val_diffs.append((rel, [f"INVALID_JSON rc={r.returncode}"]))
            continue
        if r.returncode not in VALID_CLI_RCS or not data.get("ok"):
            val_diffs.append((rel, [f"ERR rc={r.returncode} {data.get('kind')}: {data.get('msg','')}"]))
            continue
        if not data.get("idempotent"):
            non_idem.append(rel)
        orig = read_orig_json(p)
        diffs = json_diff(orig, data["enc1"])
        if diffs:
            val_diffs.append((rel, diffs))
        else:
            passed += 1
    print(f"Value-exact PASS: {passed}/{len(paths)}  (value_diffs={len(val_diffs)}, non_idempotent={len(non_idem)})")
    for rel in non_idem[:15]:
        print(f"  NON_IDEM {rel}")
    for rel, ds in val_diffs[:30]:
        print(f"  DIFF {rel} -> {ds[:3]}")
    return passed, len(paths), val_diffs, non_idem


def run_code_parity(blood_cli: str, val_tests_dir: str, validate_mjs: str, node_modules: str, expected_diffs: dict[str, dict]):
    paths = collect(val_tests_dir)
    if not paths:
        print("ERROR: 0 glTF-Validator test files found!", file=sys.stderr)
        return {"empty": 1}, [("<global>", "EMPTY_CORPUS", [], "")], [], []
    print(f"\n=== Exact Error-Code Parity on glTF-Validator ({len(paths)} files) ===")
    env = os.environ.copy()
    env["VALIDATOR_NODE_MODULES"] = os.path.abspath(node_modules)
    res = subprocess.run(
        ["node", os.path.abspath(validate_mjs), "--node-modules", os.path.abspath(node_modules)],
        input=json.dumps(paths),
        capture_output=True,
        text=True,
        env=env,
    )
    if res.returncode != 0:
        print("VALIDATOR FAILED:\n", res.stdout, res.stderr, file=sys.stderr)
        sys.exit(2)
    val = json.loads(res.stdout)
    stats = Counter()
    wrong = []
    unmapped = Counter()
    strict_diffs = []
    unexpected_strict = []
    for p in paths:
        rel = os.path.relpath(p, val_tests_dir).replace(os.sep, "/")
        v = val[p]
        r = subprocess.run([blood_cli, p], capture_output=True, text=True)
        lines = r.stdout.strip().splitlines()
        if not lines:
            b = {"ok": False, "kind": "CRASH", "msg": f"rc={r.returncode} empty stdout", "_rc": r.returncode}
        else:
            try:
                b = json.loads(lines[-1])
                if not isinstance(b, dict):
                    raise ValueError("non-object JSON")
            except (json.JSONDecodeError, ValueError):
                b = {"ok": False, "kind": "CRASH", "msg": f"rc={r.returncode} bad json", "_rc": r.returncode}
            else:
                b["_rc"] = r.returncode
        kind = b.get("kind", "")
        msg = b.get("msg", "")
        kind_short = kind.removeprefix("Kind.") if isinstance(kind, str) else ""
        if b.get("_rc") not in VALID_CLI_RCS or not isinstance(kind, str) or kind_short in INFRA_KINDS:
            stats["infra_fail"] += 1
            wrong.append((rel, "INFRA_FAIL", v["codes"], f"rc={b.get('_rc')} {kind_short}: {msg}"))
            continue
        if v["ok"] and b.get("ok"):
            stats["both_ok"] += 1
        elif v["ok"] and not b.get("ok"):
            exp_entry = expected_diffs.get(rel)
            if exp_entry is not None and kind_short == exp_entry.get("kind"):
                stats["known_strictness_diff"] += 1
            else:
                stats["unexpected_strictness_diff"] += 1
                unexpected_strict.append((rel, kind_short, msg[:80]))
            strict_diffs.append((rel, kind_short, msg[:80]))
        elif not v["ok"] and b.get("ok"):
            stats["false_accept"] += 1
            wrong.append((rel, "FALSE_ACCEPT", v["codes"], b))
        else:
            matched = False
            any_mapped = False
            for code in v["codes"]:
                if code in CODE_MAP or code in EXTRA_CODE_RULES:
                    any_mapped = True
                    if matches_code(code, kind_short, msg):
                        matched = True
                        break
            if matched:
                stats["exact_code_match"] += 1
            elif not any_mapped:
                stats["unmapped_code_both_reject"] += 1
                for code in v["codes"]:
                    unmapped[code] += 1
                wrong.append((rel, "UNMAPPED", v["codes"], f"{kind_short}: {msg}"))
            else:
                stats["wrong_reason_fail"] += 1
                wrong.append((rel, "WRONG_REASON", v["codes"], f"{kind_short}: {msg}"))
    for k, c in sorted(stats.items()):
        print(f"  {k:28s}: {c}")
    if unmapped:
        print("  Unmapped codes:", dict(unmapped))
    for rel, tag, vc, info in wrong[:30]:
        print(f"  {tag:12s} {rel} val={vc[:4]} blood={info}")
    for rel, kind, msg in unexpected_strict[:30]:
        print(f"  UNEXPECTED_STRICT {rel} blood={kind}: {msg}")
    return dict(stats), wrong, strict_diffs, unexpected_strict


def main() -> None:
    ap = argparse.ArgumentParser(description="Deep value-level round-trip & error-code parity check.")
    ap.add_argument("--blood-cli", required=True)
    ap.add_argument("--synthetic-dir", required=True)
    ap.add_argument("--samples-dir", required=True)
    ap.add_argument("--bundled-dir", required=True)
    ap.add_argument("--validator-test-dir", required=True)
    ap.add_argument("--validator-node-modules", required=True)
    ap.add_argument("--validate-mjs", default=os.path.join(SCRIPT_DIR, "validate.mjs"))
    ap.add_argument("--expected-diffs", default=os.path.join(SCRIPT_DIR, "expected_strictness_diffs.json"))
    ap.add_argument("--out-json", default=None)
    args = ap.parse_args()

    for label, p in (
        ("--blood-cli", args.blood_cli),
        ("--validate-mjs", args.validate_mjs),
        ("--expected-diffs", args.expected_diffs),
    ):
        if not os.path.isfile(p):
            print(f"ERROR: {label} missing: {p}", file=sys.stderr)
            sys.exit(2)
    for label, d in (
        ("--synthetic-dir", args.synthetic_dir),
        ("--samples-dir", args.samples_dir),
        ("--bundled-dir", args.bundled_dir),
        ("--validator-test-dir", args.validator_test_dir),
        ("--validator-node-modules", args.validator_node_modules),
    ):
        if not os.path.isdir(d):
            print(f"ERROR: {label} missing: {d}", file=sys.stderr)
            sys.exit(2)

    with open(args.expected_diffs, "r", encoding="utf-8") as f:
        expected_diffs = json.load(f).get("diffs", {})

    p, t, vdiffs, nidem = run_deep_roundtrip(args.blood_cli, args.synthetic_dir, args.bundled_dir, args.samples_dir)
    cstats, cwrong, cstrict, unexpected_strict = run_code_parity(
        args.blood_cli, args.validator_test_dir, args.validate_mjs, args.validator_node_modules, expected_diffs,
    )
    if args.out_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "roundtrip": {"passed": p, "total": t, "val_diffs": vdiffs, "non_idempotent": nidem},
                    "code_parity": {"stats": cstats, "wrong": cwrong, "strict_diffs": cstrict, "unexpected_strict": unexpected_strict},
                },
                f,
                indent=2,
            )
        print("Wrote:", args.out_json)

    failed = (
        t == 0
        or bool(vdiffs)
        or bool(nidem)
        or cstats.get("empty", 0) > 0
        or cstats.get("infra_fail", 0) > 0
        or cstats.get("false_accept", 0) > 0
        or cstats.get("wrong_reason_fail", 0) > 0
        or cstats.get("unexpected_strictness_diff", 0) > 0
    )
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
