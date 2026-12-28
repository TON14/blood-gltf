#!/usr/bin/env python3
"""Generate synthetic glTF 2.0 / GLB fixtures covering rare spec paths absent from glTF-Sample-Assets."""
import argparse
import json
import math
import os
import struct


def pad4(b: bytes, fill: bytes = b"\x00") -> bytes:
    rem = len(b) % 4
    return b if rem == 0 else b + fill * (4 - rem)


def write_glb(path: str, doc: dict, bin_data: bytes, extra_chunks=None) -> None:
    js = pad4(json.dumps(doc, separators=(",", ":")).encode("utf-8"), b" ")
    bn = pad4(bin_data, b"\x00")
    chunks = [(0x4E4F534A, js)]
    if len(bn) > 0:
        chunks.append((0x004E4942, bn))
    if extra_chunks:
        for ctype, cdata in extra_chunks:
            chunks.append((ctype, pad4(cdata, b"\x00")))
    total_len = 12 + sum(8 + len(d) for _, d in chunks)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, total_len))
        for ctype, cdata in chunks:
            f.write(struct.pack("<II", len(cdata), ctype))
            f.write(cdata)


def build_mat2_i8_tight_sparse(out_dir: str) -> None:
    # 2 MAT2 i8 elements: elem0 = [[1, 2], [3, 4]] + pad, elem1 = [[5, 6], [7, 8]] (NO trailing pad: 8+6=14)
    base = bytearray([
        1, 2, 0, 0,   3, 4, 0, 0,   # elem 0 (8 bytes)
        5, 6, 0, 0,   7, 8,         # elem 1 (6 bytes tight!)
    ])
    while len(base) % 4 != 0:
        base.append(0)
    # sparse overrides index 1 -> [[-10, 20], [-30, 40]] (6 bytes tight!)
    sp_vals_off = len(base)
    base += bytes([246, 20, 0, 0, 226, 40])  # signed i8: -10, 20, -30, 40
    while len(base) % 4 != 0:
        base.append(0)
    sp_idx_off = len(base)
    base += bytes([1])  # u8 index 1
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(base)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 14},
            {"buffer": 0, "byteOffset": sp_vals_off, "byteLength": 6},
            {"buffer": 0, "byteOffset": sp_idx_off, "byteLength": 1},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5120,
                "count": 2,
                "type": "MAT2",
                "min": [1, 2, 3, 4],
                "max": [5, 6, 7, 8],
            },
            {
                "bufferView": 0,
                "componentType": 5120,
                "count": 2,
                "type": "MAT2",
                "sparse": {
                    "count": 1,
                    "indices": {"bufferView": 2, "componentType": 5121},
                    "values": {"bufferView": 1},
                },
            },
        ],
    }
    write_glb(os.path.join(out_dir, "mat2_i8_tight_sparse.glb"), doc, bytes(base))


def build_mat2_u8_stride(out_dir: str) -> None:
    data = bytes([
        10, 20, 0xAA, 0xAA, 30, 40, 0xBB, 0xBB, 0xCC, 0xCC, 0xDD, 0xDD,
        50, 60, 0xAA, 0xAA, 70, 80,
    ])
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(data)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(data), "byteStride": 12}],
        "accessors": [{
            "bufferView": 0, "componentType": 5121, "count": 2, "type": "MAT2",
            "min": [10, 20, 30, 40], "max": [50, 60, 70, 80],
        }],
    }
    write_glb(os.path.join(out_dir, "mat2_u8_stride.glb"), doc, data)


def build_mat3_i8_tight_sparse(out_dir: str) -> None:
    base = bytearray([
        1, 2, 3, 0,    4, 5, 6, 0,    7, 8, 9, 0,
        246, 247, 248, 0,  10, 11, 12, 0,  13, 14, 15,
    ])
    base.append(0)
    sp_vals_off = len(base)
    base += bytes([20, 21, 22, 0, 23, 24, 25, 0, 26, 27, 28])
    base.append(0)
    sp_idx_off = len(base)
    base += struct.pack("<H", 0)
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(base)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 23},
            {"buffer": 0, "byteOffset": sp_vals_off, "byteLength": 11},
            {"buffer": 0, "byteOffset": sp_idx_off, "byteLength": 2},
        ],
        "accessors": [
            {
                "bufferView": 0, "componentType": 5120, "count": 2, "type": "MAT3",
                "sparse": {
                    "count": 1,
                    "indices": {"bufferView": 2, "componentType": 5123},
                    "values": {"bufferView": 1},
                },
            }
        ],
    }
    write_glb(os.path.join(out_dir, "mat3_i8_tight_sparse.glb"), doc, bytes(base))


def build_mat3_u16_tight_sparse(out_dir: str) -> None:
    e0 = struct.pack("<HHH", 1, 2, 3) + b"\x00\x00" + struct.pack("<HHH", 4, 5, 6) + b"\x00\x00" + struct.pack("<HHH", 7, 8, 9) + b"\x00\x00"
    e1 = struct.pack("<HHH", 10, 11, 12) + b"\x00\x00" + struct.pack("<HHH", 13, 14, 15) + b"\x00\x00" + struct.pack("<HHH", 16, 17, 18)
    assert len(e0) == 24 and len(e1) == 22
    buf = b"\x00\x00" + e0 + e1
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 2, "byteLength": 46}],
        "accessors": [{"bufferView": 0, "componentType": 5123, "count": 2, "type": "MAT3"}],
    }
    write_glb(os.path.join(out_dir, "mat3_u16_tight.glb"), doc, buf)


def build_mat3_f32(out_dir: str) -> None:
    m0 = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0]
    m1 = [-1.5, 0.25, 3.5, 0.0, 2.0, -4.0, 5.25, -6.5, 7.75]
    buf = struct.pack("<18f", *(m0 + m1))
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(buf)}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 2, "type": "MAT3"}],
    }
    write_glb(os.path.join(out_dir, "mat3_f32.glb"), doc, buf)


def build_norm_all_types(out_dir: str) -> None:
    b_i8 = struct.pack("<4b", -128, -127, 0, 127)
    b_u8 = struct.pack("<4B", 0, 127, 128, 255)
    b_i16 = struct.pack("<4h", -32768, -32767, 0, 32767)
    b_u16 = struct.pack("<4H", 0, 32767, 32768, 65535)
    buf = b_i8 + b_u8 + b_i16 + b_u16
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 4},
            {"buffer": 0, "byteOffset": 4, "byteLength": 4},
            {"buffer": 0, "byteOffset": 8, "byteLength": 8},
            {"buffer": 0, "byteOffset": 16, "byteLength": 8},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5120, "normalized": True, "count": 4, "type": "SCALAR"},
            {"bufferView": 1, "componentType": 5121, "normalized": True, "count": 4, "type": "SCALAR"},
            {"bufferView": 2, "componentType": 5122, "normalized": True, "count": 4, "type": "SCALAR"},
            {"bufferView": 3, "componentType": 5123, "normalized": True, "count": 4, "type": "SCALAR"},
        ],
    }
    write_glb(os.path.join(out_dir, "norm_all_types.glb"), doc, buf)


def build_anim_cubic_step_linear(out_dir: str) -> None:
    times = [0.5, 1.5, 3.0]
    pos_lin = [(0.0, 1.0, 2.0), (3.0, -1.0, 4.0), (6.0, 2.0, -2.0)]
    q0 = [0.0, 0.0, 0.0, 1.0]
    q1 = [0.0, 0.0, -math.sin(0.5), -math.cos(0.5)]
    q2 = [math.sin(0.3), 0.0, 0.0, math.cos(0.3)]
    pos_cubic = [
        (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (2.0, 1.0, -1.0),
        (-1.0, 0.5, 0.5), (1.0, 2.0, 3.0), (0.5, -0.5, 1.0),
        (1.0, 1.0, 0.0), (4.0, 0.0, -1.0), (0.0, 0.0, 0.0),
    ]
    w_cubic = [
        0.0, 0.0,  0.0, 1.0,  0.5, -0.5,
        -0.2, 0.2, 0.8, 0.2,  0.3, 0.4,
        0.1, -0.1, 0.2, 0.9,  0.0, 0.0,
    ]
    tri_pos = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
    mt0 = [(0, 0, 0.5), (0, 0, 0), (0, 0, 0)]
    mt1 = [(0, 0, 0), (0, 0.5, 0), (0, 0, 0)]
    t_single = [2.0]
    s_single = [(2.0, 3.0, 4.0)]

    parts = []
    bvs = []

    def add_bv(raw: bytes) -> int:
        off = sum(len(x) for x in parts)
        parts.append(pad4(raw))
        bvs.append({"buffer": 0, "byteOffset": off, "byteLength": len(raw)})
        return len(bvs) - 1

    bv_tri = add_bv(struct.pack("<9f", *[c for p in tri_pos for c in p]))
    bv_mt0 = add_bv(struct.pack("<9f", *[c for p in mt0 for c in p]))
    bv_mt1 = add_bv(struct.pack("<9f", *[c for p in mt1 for c in p]))
    bv_t = add_bv(struct.pack("<3f", *times))
    bv_pl = add_bv(struct.pack("<9f", *[c for p in pos_lin for c in p]))
    bv_ql = add_bv(struct.pack("<12f", *(q0 + q1 + q2)))
    bv_pc = add_bv(struct.pack("<27f", *[c for p in pos_cubic for c in p]))
    bv_wc = add_bv(struct.pack("<18f", *w_cubic))
    bv_ts = add_bv(struct.pack("<1f", *t_single))
    bv_ss = add_bv(struct.pack("<3f", *[c for p in s_single for c in p]))

    buf = b"".join(parts)
    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0, 1]}],
        "nodes": [
            {"mesh": 0, "translation": [0, 0, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]},
            {"translation": [1, 2, 3]},
        ],
        "meshes": [{
            "primitives": [{
                "attributes": {"POSITION": 0},
                "targets": [{"POSITION": 1}, {"POSITION": 2}],
            }],
            "weights": [0.0, 0.0],
        }],
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": bvs,
        "accessors": [
            {"bufferView": bv_tri, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]},
            {"bufferView": bv_mt0, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [0, 0, 0.5]},
            {"bufferView": bv_mt1, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [0, 0.5, 0]},
            {"bufferView": bv_t, "componentType": 5126, "count": 3, "type": "SCALAR", "min": [0.5], "max": [3.0]},
            {"bufferView": bv_pl, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": bv_ql, "componentType": 5126, "count": 3, "type": "VEC4"},
            {"bufferView": bv_pc, "componentType": 5126, "count": 9, "type": "VEC3"},
            {"bufferView": bv_wc, "componentType": 5126, "count": 18, "type": "SCALAR"},
            {"bufferView": bv_ts, "componentType": 5126, "count": 1, "type": "SCALAR", "min": [2.0], "max": [2.0]},
            {"bufferView": bv_ss, "componentType": 5126, "count": 1, "type": "VEC3"},
        ],
        "animations": [
            {
                "samplers": [
                    {"input": 3, "output": 4, "interpolation": "LINEAR"},
                    {"input": 3, "output": 5, "interpolation": "LINEAR"},
                    {"input": 3, "output": 7, "interpolation": "CUBICSPLINE"},
                    {"input": 3, "output": 6, "interpolation": "CUBICSPLINE"},
                    {"input": 8, "output": 9, "interpolation": "STEP"},
                ],
                "channels": [
                    {"sampler": 0, "target": {"node": 0, "path": "translation"}},
                    {"sampler": 1, "target": {"node": 0, "path": "rotation"}},
                    {"sampler": 2, "target": {"node": 0, "path": "weights"}},
                    {"sampler": 3, "target": {"node": 1, "path": "translation"}},
                    {"sampler": 4, "target": {"node": 1, "path": "scale"}},
                ],
            }
        ],
    }
    write_glb(os.path.join(out_dir, "anim_cubic_step_linear.glb"), doc, buf)


def build_skin_no_ibm_and_extra_chunk(out_dir: str) -> None:
    pos = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    joints = struct.pack("<12B", 0, 1, 0, 0,  0, 1, 0, 0,  0, 1, 0, 0)
    weights = struct.pack("<12f", 0.7, 0.3, 0, 0,  0.5, 0.5, 0, 0,  0.2, 0.8, 0, 0)
    buf = pos + joints + weights
    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [
            {"children": [1, 2], "translation": [1.0, 2.0, 3.0], "scale": [2.0, 2.0, 2.0]},
            {"rotation": [0.0, math.sin(0.25), 0.0, math.cos(0.25)], "translation": [0.5, 0.0, 0.0]},
            {"mesh": 0, "skin": 0},
        ],
        "skins": [{"joints": [0, 1], "skeleton": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "JOINTS_0": 1, "WEIGHTS_0": 2}}]}],
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos)},
            {"buffer": 0, "byteOffset": len(pos), "byteLength": len(joints)},
            {"buffer": 0, "byteOffset": len(pos) + len(joints), "byteLength": len(weights)},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 0]},
            {"bufferView": 1, "componentType": 5121, "count": 3, "type": "VEC4"},
            {"bufferView": 2, "componentType": 5126, "count": 3, "type": "VEC4"},
        ],
    }
    write_glb(os.path.join(out_dir, "skin_no_ibm_extra_chunk.glb"), doc, buf, extra_chunks=[(0x54584554, b"TEST_EXT")])


def build_tiny_triangles_normals(out_dir: str) -> None:
    s = 1e-5
    pos = struct.pack("<9f", 0, 0, 0, s, 0, 0, 0, s, 0)
    idx = struct.pack("<3H", 0, 1, 2) + b"\x00\x00"
    buf = pos + idx
    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "scale": [1000.0, 1000.0, 1000.0], "translation": [5.0, -3.0, 2.0]}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos)},
            {"buffer": 0, "byteOffset": len(pos), "byteLength": 6},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3", "min": [0, 0, 0], "max": [s, s, 0]},
            {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"},
        ],
    }
    write_glb(os.path.join(out_dir, "tiny_triangles_normals.glb"), doc, buf)


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate synthetic glTF 2.0 / GLB fixtures.")
    ap.add_argument("--out-dir", required=True, help="Output directory for generated .glb fixtures")
    args = ap.parse_args()

    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    build_mat2_i8_tight_sparse(out_dir)
    build_mat2_u8_stride(out_dir)
    build_mat3_i8_tight_sparse(out_dir)
    build_mat3_u16_tight_sparse(out_dir)
    build_mat3_f32(out_dir)
    build_norm_all_types(out_dir)
    build_anim_cubic_step_linear(out_dir)
    build_skin_no_ibm_and_extra_chunk(out_dir)
    build_tiny_triangles_normals(out_dir)
    files = sorted(os.listdir(out_dir))
    print(f"Generated {len(files)} synthetic fixtures in {out_dir}:", files)


if __name__ == "__main__":
    main()
