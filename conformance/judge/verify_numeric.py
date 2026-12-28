#!/usr/bin/env python3
"""Independent numerical differential verifier: blood-gltf vs cgltf (MIT) & numpy (glTF 2.0 Appendix C)."""
import argparse
import glob
import json
import math
import os
import struct
import subprocess
import sys
from collections import Counter
import numpy as np

TEX_SLOT_KEYS = {
    "baseColor": ("pbrMetallicRoughness", "baseColorTexture"),
    "metallicRoughness": ("pbrMetallicRoughness", "metallicRoughnessTexture"),
    "normal": ("normalTexture",),
    "occlusion": ("occlusionTexture",),
    "emissive": ("emissiveTexture",),
}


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


def read_raw_doc(path: str) -> dict:
    if path.lower().endswith(".glb"):
        with open(path, "rb") as f:
            raw = f.read()
        jlen = struct.unpack_from("<I", raw, 12)[0]
        return json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def is_meshopt_fallback_buf(buf: dict) -> bool:
    if not isinstance(buf, dict):
        return False
    exts = buf.get("extensions", {})
    if not isinstance(exts, dict):
        return False
    for k in ("EXT_meshopt_compression", "KHR_meshopt_compression"):
        ext = exts.get(k)
        if isinstance(ext, dict) and ext.get("fallback") is True:
            return True
    return False


def is_placeholder_only_gltf(path: str, raw_doc: dict) -> bool:
    if path.lower().endswith(".glb"):
        return False
    bufs = raw_doc.get("buffers", [])
    if not bufs:
        return False
    return all(isinstance(b, dict) and "uri" not in b and not is_meshopt_fallback_buf(b) for b in bufs)


def is_draco_acc(raw_doc: dict, acc_idx: int) -> bool:
    for m in raw_doc.get("meshes", []):
        for p in m.get("primitives", []):
            exts = p.get("extensions", {})
            if isinstance(exts, dict) and "KHR_draco_mesh_compression" in exts:
                if p.get("indices") == acc_idx:
                    return True
                for v in p.get("attributes", {}).values():
                    if v == acc_idx:
                        return True
    return False


def is_meshopt_acc(raw_doc: dict, acc_idx: int) -> bool:
    accs = raw_doc.get("accessors", [])
    if acc_idx >= len(accs):
        return False
    bv_idx = accs[acc_idx].get("bufferView")
    if bv_idx is None:
        return False
    bvs = raw_doc.get("bufferViews", [])
    if bv_idx >= len(bvs):
        return False
    exts = bvs[bv_idx].get("extensions", {})
    return isinstance(exts, dict) and ("EXT_meshopt_compression" in exts or "KHR_meshopt_compression" in exts)


def load_blood(blood_cli: str, path: str) -> dict:
    r = subprocess.run([blood_cli, "--dump-numeric", path], capture_output=True, text=True)
    lines = r.stdout.strip().splitlines()
    if not lines:
        return {"ok": False, "kind": "EMPTY", "msg": f"rc={r.returncode} stderr={r.stderr[:200]}"}
    try:
        data = json.loads(lines[-1])
        if not isinstance(data, dict):
            raise ValueError("non-object JSON")
    except (json.JSONDecodeError, ValueError):
        return {"ok": False, "kind": "BAD_JSON", "msg": f"rc={r.returncode} stdout={r.stdout[:200]}"}
    if r.returncode != 0 and data.get("ok"):
        return {"ok": False, "kind": "BAD_RC", "msg": f"rc={r.returncode} with ok=true"}
    data["_rc"] = r.returncode
    return data


def load_cgltf(cgltf_cli: str, path: str) -> dict:
    r = subprocess.run([cgltf_cli, path], capture_output=True, text=True)
    lines = r.stdout.strip().splitlines()
    if not lines:
        return {"ok": False, "parse_res": r.returncode}
    try:
        data = json.loads(lines[-1])
        if not isinstance(data, dict):
            raise ValueError("non-object JSON")
    except (json.JSONDecodeError, ValueError):
        return {"ok": False, "parse_res": r.returncode, "msg": "invalid JSON"}
    if r.returncode != 0 and data.get("ok"):
        data["ok"] = False
        data["parse_res"] = r.returncode
    return data


def np_hermite(v0, out_t, v1, in_t, dt, u):
    u2 = u * u
    u3 = u2 * u
    h00 = 2.0 * u3 - 3.0 * u2 + 1.0
    h10 = u3 - 2.0 * u2 + u
    h01 = -2.0 * u3 + 3.0 * u2
    h11 = u3 - u2
    return h00 * v0 + h10 * (dt * out_t) + h01 * v1 + h11 * (dt * in_t)


def np_normalize_q(q):
    q = np.asarray(q, dtype=np.float64)
    n = np.linalg.norm(q)
    return np.array([0.0, 0.0, 0.0, 1.0]) if n == 0 else q / n


def np_slerp(a, b, t):
    a = np_normalize_q(a)
    b = np_normalize_q(b)
    dot = float(np.dot(a, b))
    if dot < 0.0:
        b = -b
        dot = -dot
    if dot > 0.9995:
        return np_normalize_q(a + t * (b - a))
    theta0 = math.acos(min(1.0, dot))
    theta = theta0 * t
    st0 = math.sin(theta0)
    st = math.sin(theta)
    s0 = math.cos(theta) - dot * st / st0
    s1 = st / st0
    return np_normalize_q(s0 * a + s1 * b)


def np_sample_channel(times, vals, interp, path, t, ncomp):
    if ncomp <= 0:
        raise ValueError(f"invalid ncomp={ncomp}")
    times = np.asarray(times, dtype=np.float64)
    n = len(times)
    mult = 3 if interp == "CUBICSPLINE" else 1
    if len(vals) != n * mult * ncomp:
        raise ValueError(f"animation value length {len(vals)} != {n}*{mult}*{ncomp}")
    if n == 1 or t <= times[0]:
        idx, u = 0, 0.0
    elif t >= times[-1]:
        idx, u = n - 1, 0.0
    else:
        idx = int(np.searchsorted(times, t, side="right") - 1)
        idx = max(0, min(idx, n - 2))
        u = float((t - times[idx]) / (times[idx + 1] - times[idx]))

    if interp == "CUBICSPLINE":
        arr = np.asarray(vals, dtype=np.float64).reshape(n, 3, ncomp)
        if idx + 1 >= n or t <= times[0]:
            out = arr[idx, 1]
        else:
            dt = times[idx + 1] - times[idx]
            out = np_hermite(arr[idx, 1], arr[idx, 2], arr[idx + 1, 1], arr[idx + 1, 0], dt, u)
        return np_normalize_q(out) if path == "rotation" else out

    arr = np.asarray(vals, dtype=np.float64).reshape(n, ncomp)
    if idx + 1 >= n or interp == "STEP" or t <= times[0]:
        out = arr[idx]
        return np_normalize_q(out) if path == "rotation" else out
    if path == "rotation":
        return np_slerp(arr[idx], arr[idx + 1], u)
    return arr[idx] + u * (arr[idx + 1] - arr[idx])


def compare_arrays(a, b, rtol=1e-5, atol=1e-5):
    aa = np.array([0.0 if x is None else x for x in a], dtype=np.float64)
    bb = np.array([0.0 if x is None else x for x in b], dtype=np.float64)
    if aa.shape != bb.shape:
        return False, f"shape {aa.shape} != {bb.shape}"
    na = [i for i, x in enumerate(a) if x is None]
    nb = [i for i, x in enumerate(b) if x is None]
    if na != nb:
        return False, f"nan/null mismatch {na[:5]} vs {nb[:5]}"
    if len(aa) == 0:
        return True, ""
    diff = np.abs(aa - bb)
    tol = atol + rtol * np.abs(bb)
    bad = diff > tol
    if np.any(bad):
        idx = int(np.argmax(diff - tol))
        return False, f"max_err@{idx}: blood={aa[idx]} ref={bb[idx]} diff={diff[idx]:.3e}"
    return True, ""


def get_source_tex_transform(raw_doc: dict, mat_i: int, slot: str) -> dict | None:
    keys = TEX_SLOT_KEYS.get(slot)
    if not keys:
        return None
    mats = raw_doc.get("materials", [])
    if mat_i >= len(mats):
        return None
    node = mats[mat_i]
    for k in keys:
        if not isinstance(node, dict):
            return None
        node = node.get(k)
    if not isinstance(node, dict):
        return None
    exts = node.get("extensions", {})
    if not isinstance(exts, dict):
        return None
    tt = exts.get("KHR_texture_transform")
    return tt if isinstance(tt, dict) else None


def main() -> None:
    ap = argparse.ArgumentParser(description="Numeric parity verifier vs cgltf and numpy.")
    ap.add_argument("--blood-cli", required=True)
    ap.add_argument("--cgltf-cli", required=True)
    ap.add_argument("--synthetic-dir", required=True)
    ap.add_argument("--samples-dir", required=True)
    ap.add_argument("--bundled-dir", required=True)
    ap.add_argument("--out-json", default=None)
    args = ap.parse_args()

    for label, d in (
        ("--synthetic-dir", args.synthetic_dir),
        ("--samples-dir", args.samples_dir),
        ("--bundled-dir", args.bundled_dir),
    ):
        if not os.path.isdir(d):
            print(f"ERROR: {label} does not exist: {d}", file=sys.stderr)
            sys.exit(2)
    if not os.path.isfile(args.blood_cli):
        print(f"ERROR: --blood-cli missing: {args.blood_cli}", file=sys.stderr)
        sys.exit(2)
    if not os.path.isfile(args.cgltf_cli):
        print(f"ERROR: --cgltf-cli missing: {args.cgltf_cli}", file=sys.stderr)
        sys.exit(2)

    paths = collect(args.synthetic_dir) + collect(args.bundled_dir) + collect(args.samples_dir)
    if not paths:
        print("ERROR: 0 models found for numeric verification!", file=sys.stderr)
        sys.exit(1)

    base_dirs = [args.synthetic_dir, args.bundled_dir, args.samples_dir]
    print(f"Checking numeric parity across {len(paths)} models (synthetic + bundled + full Sample-Assets)...")

    axes = Counter()
    fails = []
    cgltf_val_diffs = []
    checked = 0
    skipped_placeholder = 0

    for p in paths:
        rel = rel_for(p, base_dirs)
        try:
            raw_doc = read_raw_doc(p)
        except Exception as exc:
            fails.append((rel, "RAW_DOC_FAIL", str(exc)))
            continue

        b = load_blood(args.blood_cli, p)
        if not b.get("ok"):
            fails.append((rel, "BLOOD_FAIL", f"{b.get('kind')}: {b.get('msg','')}"))
            continue
        raw_placeholder_only = is_placeholder_only_gltf(p, raw_doc)
        if b.get("skip_placeholder"):
            if raw_placeholder_only:
                skipped_placeholder += 1
                continue
            fails.append((rel, "SPOOFED_SKIP_PLACEHOLDER", "DUT returned skip_placeholder=true for non-placeholder asset"))
            continue
        if raw_placeholder_only:
            skipped_placeholder += 1
            continue

        c = load_cgltf(args.cgltf_cli, p)
        if not c.get("ok"):
            fails.append((rel, "CGLTF_PARSE_FAIL", f"parse_res={c.get('parse_res')}"))
            continue
        if c.get("validate_res", 0) != 0:
            cgltf_val_diffs.append((rel, c.get("validate_res")))
        if c.get("buf_res", 0) != 0:
            fails.append((rel, "CGLTF_BUF_FAIL", f"buf_res={c.get('buf_res')}"))
            continue

        checked += 1

        # 1. World matrices: blood vs cgltf (column-major 4x4)
        bw = b["world_matrices"]
        cw = c["world_matrices"]
        if len(bw) != len(cw):
            fails.append((rel, "WORLD_MAT_COUNT", f"{len(bw)} != {len(cw)}"))
            continue
        ok_w = True
        for ni in range(len(bw)):
            ok, msg = compare_arrays(bw[ni], cw[ni], rtol=1e-4, atol=1e-4)
            if not ok:
                fails.append((rel, "WORLD_MAT", f"node[{ni}]: {msg}"))
                ok_w = False
                break
        if ok_w:
            axes["world_matrices_ok"] += 1

        # 2. Accessors: blood vs cgltf (floats + uints + MAT2/MAT3 + sparse + normalized)
        ba = b["accessors"]
        ca = c["accessors"]
        if len(ba) != len(ca):
            fails.append((rel, "ACCESSOR_COUNT", f"{len(ba)} != {len(ca)}"))
            continue
        cgltf_floats = {}
        cgltf_uints = {}
        codec_skipped_accs = set()
        ok_all_acc = True
        for i in range(len(ba)):
            bi, ci = ba[i], ca[i]
            is_codec = bool(ci["meshopt"] or is_draco_acc(raw_doc, i) or is_meshopt_acc(raw_doc, i))
            if is_codec:
                codec_skipped_accs.add(i)
                axes["accessors_skipped_codec"] += 1
                continue
            if bi.get("skip"):
                fails.append((rel, "SPOOFED_ACCESSOR_SKIP", f"acc[{i}] DUT returned skip=true for non-codec accessor"))
                ok_all_acc = False
                continue
            if "floats_ok" not in ci or "uints_ok" not in ci:
                fails.append((rel, "CGLTF_SCHEMA_ERROR", f"acc[{i}] missing floats_ok/uints_ok keys"))
                ok_all_acc = False
                continue
            if not ci["floats_ok"]:
                fails.append((rel, "CGLTF_FLOAT_READ_FAIL", f"acc[{i}] ({bi['type']}) failed in cgltf"))
                ok_all_acc = False
                continue
            if not ci["uints_ok"]:
                fails.append((rel, "CGLTF_UINT_READ_FAIL", f"acc[{i}] ({bi['type']}) uint read failed in cgltf"))
                ok_all_acc = False
                continue
            if bi["floats"] is None or ci["floats"] is None:
                if bi["count"] > 0:
                    fails.append((rel, "MISSING_ACCESSOR_FLOATS", f"acc[{i}] count={bi['count']}"))
                    ok_all_acc = False
                continue
            ref_floats = ci["floats"]
            if ci.get("norm") and ci.get("comp") in (1, 3):  # cgltf_component_type_r_8 / r_16
                # Per glTF 2.0 §3.6.2.1, signed normalized BYTE/SHORT must clamp to [-1.0, 1.0];
                # upstream cgltf.h returns -128/127 and -32768/32767 unclamped.
                clamped = 0
                out_ref = []
                for x in ref_floats:
                    if x is not None and x < -1.0:
                        clamped += 1
                        out_ref.append(-1.0)
                    else:
                        out_ref.append(x)
                ref_floats = out_ref
                axes["signed_norm_clamped_checked"] += clamped
            ok, msg = compare_arrays(bi["floats"], ref_floats, rtol=1e-5, atol=1e-5)
            if not ok:
                fails.append((rel, "ACCESSOR_FLOATS", f"acc[{i}] ({bi['type']}, sparse={ci['sparse']}): {msg}"))
                ok_all_acc = False
                break
            cgltf_floats[i] = ref_floats
            if ci["uints"] is not None:
                if bi["uints"] is None:
                    fails.append((rel, "MISSING_ACCESSOR_UINTS", f"acc[{i}]: DUT omitted uints present in cgltf"))
                    ok_all_acc = False
                    break
                if bi["uints"] != ci["uints"]:
                    fails.append((rel, "ACCESSOR_UINTS", f"acc[{i}]: uint value mismatch (len {len(bi['uints'])} vs {len(ci['uints'])})"))
                    ok_all_acc = False
                    break
                cgltf_uints[i] = ci["uints"]
                axes["accessor_uints_ok"] += 1
            axes["accessors_ok"] += 1
        if ok_all_acc:
            axes["models_all_accessors_ok"] += 1

        # 3. Mesh bounds: blood vs independent numpy min/max over cgltf POSITION accessors.
        raw_meshes = raw_doc.get("meshes", [])
        b_mesh_bounds = b["mesh_bounds"]
        cgltf_mesh_bounds: dict[int, tuple[list[float], list[float]] | None] = {}
        if len(b_mesh_bounds) != len(raw_meshes):
            fails.append((rel, "MESH_BOUNDS_COUNT", f"{len(b_mesh_bounds)} != {len(raw_meshes)}"))
        else:
            for mi, mb in enumerate(b_mesh_bounds):
                pts_chunks = []
                skip_mesh = False
                for prim in raw_meshes[mi].get("primitives", []):
                    pos_idx = prim.get("attributes", {}).get("POSITION")
                    if pos_idx is None:
                        continue
                    if pos_idx in codec_skipped_accs:
                        skip_mesh = True
                        break
                    if pos_idx not in cgltf_floats:
                        fails.append((rel, "MESH_BOUNDS_MISSING_POS", f"mesh[{mi}] pos acc[{pos_idx}] missing from cgltf"))
                        skip_mesh = True
                        break
                    arr = np.asarray(cgltf_floats[pos_idx], dtype=np.float64)
                    if arr.size > 0:
                        pts_chunks.append(arr.reshape(-1, 3))
                if skip_mesh:
                    cgltf_mesh_bounds[mi] = None
                    continue
                if not pts_chunks:
                    cgltf_mesh_bounds[mi] = None
                    if mb is not None:
                        fails.append((rel, "MESH_BOUNDS_EMPTY", f"mesh[{mi}] reported bounds with no POSITION vertices"))
                    continue
                all_pts = np.vstack(pts_chunks)
                ref_lo = all_pts.min(axis=0).tolist()
                ref_hi = all_pts.max(axis=0).tolist()
                cgltf_mesh_bounds[mi] = (ref_lo, ref_hi)
                if mb is None:
                    fails.append((rel, "MESH_BOUNDS_DROPPED", f"mesh[{mi}] DUT returned null bounds for non-codec POSITION mesh"))
                    continue
                ok_mb, msg_mb = compare_arrays(mb[0] + mb[1], ref_lo + ref_hi, rtol=1e-4, atol=1e-4)
                if not ok_mb:
                    fails.append((rel, "MESH_BOUNDS", f"mesh[{mi}]: {msg_mb}"))
                else:
                    axes["mesh_bounds_checked"] += 1

        # 4. Skin matrices: blood vs numpy (cgltf world[joint] * cgltf IBM) — never trust DUT null/length!
        raw_skins = raw_doc.get("skins", [])
        b_skins = b["skin_matrices"]
        if len(b_skins) != len(raw_skins):
            fails.append((rel, "SKIN_COUNT", f"{len(b_skins)} != {len(raw_skins)}"))
        else:
            for si, sms in enumerate(b_skins):
                sk = raw_skins[si]
                ibm_idx = sk.get("inverseBindMatrices")
                ibm_is_codec = (ibm_idx is not None) and (ibm_idx in codec_skipped_accs)
                if ibm_is_codec:
                    axes["skins_skipped_codec"] += 1
                    continue
                if sms is None:
                    fails.append((rel, "SKIN_DROPPED", f"skin[{si}] DUT returned null for non-codec skin"))
                    continue
                if len(sms) != len(sk["joints"]):
                    fails.append((rel, "SKIN_JOINTS_COUNT", f"skin[{si}] {len(sms)} != {len(sk['joints'])}"))
                    continue
                ibms = None
                if ibm_idx is not None:
                    if ibm_idx not in cgltf_floats:
                        fails.append((rel, "SKIN_MISSING_IBM", f"skin[{si}] IBM acc[{ibm_idx}] missing from cgltf"))
                        continue
                    ibms = np.array(cgltf_floats[ibm_idx], dtype=np.float64).reshape(-1, 4, 4)
                ok_s = True
                for ji, jn in enumerate(sk["joints"]):
                    W = np.array(cw[jn], dtype=np.float64).reshape(4, 4).T
                    IBM = ibms[ji].T if ibms is not None else np.eye(4)
                    ref = (W @ IBM).T.reshape(16).tolist()
                    ok, msg = compare_arrays(sms[ji], ref, rtol=1e-4, atol=1e-4)
                    if not ok:
                        fails.append((rel, "SKIN_MAT", f"skin[{si}].joint[{ji}]: {msg}"))
                        ok_s = False
                        break
                if ok_s:
                    axes["skin_matrices_ok"] += 1

        # 5. KHR_texture_transform mat3: blood vs numpy T * R * S parsed directly from source glTF/GLB JSON!
        for tt in b["tex_transforms"]:
            src_tt = get_source_tex_transform(raw_doc, tt["mat"], tt["slot"])
            if src_tt is None:
                fails.append((rel, "TEX_TRANSFORM_MISSING_SRC", f"mat[{tt['mat']}].{tt['slot']} missing in source JSON"))
                continue
            ox, oy = src_tt.get("offset", [0.0, 0.0])
            sx, sy = src_tt.get("scale", [1.0, 1.0])
            rot = float(src_tt.get("rotation", 0.0))
            s, co = math.sin(rot), math.cos(rot)
            T = np.array([[1, 0, ox], [0, 1, oy], [0, 0, 1]], dtype=np.float64)
            R = np.array([[co, s, 0], [-s, co, 0], [0, 0, 1]], dtype=np.float64)
            S = np.array([[sx, 0, 0], [0, sy, 0], [0, 0, 1]], dtype=np.float64)
            ref = (T @ R @ S).T.reshape(9).tolist()
            ok, msg = compare_arrays(tt["mat3"], ref, rtol=1e-12, atol=1e-12)
            if not ok:
                fails.append((rel, "TEX_TRANSFORM", f"mat[{tt['mat']}].{tt['slot']}: {msg}"))
            else:
                axes["tex_transforms_ok"] += 1

        # 6. Animation sampling: blood vs independent numpy Appendix C (using cgltf accessors)
        for an in b["anim_samples"]:
            in_i, out_i = an["in"], an["out"]
            if in_i in codec_skipped_accs or out_i in codec_skipped_accs:
                axes["anim_channels_skipped_codec"] += 1
                continue
            if in_i not in cgltf_floats or out_i not in cgltf_floats:
                fails.append((rel, "ANIM_MISSING_ACC", f"anim[{an['anim']}].ch[{an['ch']}] in={in_i} out={out_i} missing"))
                continue
            times = cgltf_floats[in_i]
            vals = cgltf_floats[out_i]
            path = an["path"]
            interp = an["interp"]
            if path in ("translation", "scale"):
                ncomp = 3
            elif path == "rotation":
                ncomp = 4
            elif path == "weights":
                mult = 3 if interp == "CUBICSPLINE" else 1
                denom = len(times) * mult
                if denom == 0 or len(vals) % denom != 0:
                    fails.append((rel, "ANIM_WEIGHT_SHAPE", f"anim[{an['anim']}].ch[{an['ch']}] len={len(vals)} denom={denom}"))
                    continue
                ncomp = len(vals) // denom
            else:
                continue
            ok_a = True
            for pk, t in enumerate(an["probes"]):
                try:
                    ref = np_sample_channel(times, vals, interp, path, t, ncomp)
                except ValueError as exc:
                    fails.append((rel, "ANIM_SHAPE", f"anim[{an['anim']}].ch[{an['ch']}]: {exc}"))
                    ok_a = False
                    break
                got = np.array(an["samples"][pk], dtype=np.float64)
                if path == "rotation" and np.dot(got, ref) < 0.0:
                    got = -got
                ok, msg = compare_arrays(got.tolist(), ref.tolist(), rtol=1e-4, atol=1e-4)
                if not ok:
                    fails.append((rel, "ANIM_SAMPLE", f"anim[{an['anim']}].ch[{an['ch']}] {interp}/{path} t={t}: {msg}"))
                    ok_a = False
                    break
            if ok_a:
                axes["anim_channels_ok"] += 1

        # 7. compute_smooth_normals & transform_aabb vs independent numpy + cgltf world matrices & mesh bounds!
        for sn in b["smooth_normals"]:
            pa, ia, ni = sn["pos"], sn["idx"], sn["node"]
            if pa in codec_skipped_accs or ia in codec_skipped_accs:
                axes["smooth_normals_skipped_codec"] += 1
                continue
            if pa not in cgltf_floats or ia not in cgltf_uints:
                fails.append((rel, "SMOOTH_NORMALS_MISSING_ACC", f"mesh[{sn['mesh']}] pos={pa} idx={ia}"))
                continue
            pos = np.array(cgltf_floats[pa], dtype=np.float64).reshape(-1, 3)
            ids = cgltf_uints[ia]
            acc = np.zeros_like(pos)
            for t in range(0, len(ids), 3):
                i0, i1, i2 = ids[t], ids[t + 1], ids[t + 2]
                e1 = pos[i1] - pos[i0]
                e2 = pos[i2] - pos[i0]
                cr = np.cross(e1, e2)
                acc[i0] += cr
                acc[i1] += cr
                acc[i2] += cr
            norms = np.linalg.norm(acc, axis=1)
            ref_n = np.where(norms[:, None] > 0, acc / np.maximum(norms[:, None], 1e-300), np.array([0.0, 1.0, 0.0]))
            ok, msg = compare_arrays(sn["normals"], ref_n.reshape(-1).tolist(), rtol=1e-4, atol=1e-4)
            if not ok:
                fails.append((rel, "SMOOTH_NORMALS", f"mesh[{sn['mesh']}]: {msg}"))
            else:
                axes["smooth_normals_ok"] += 1
            ref_mb = cgltf_mesh_bounds.get(sn["mesh"])
            if ref_mb is None:
                fails.append((rel, "TRANSFORM_AABB_MISSING_BOUNDS", f"node[{ni}] mesh[{sn['mesh']}]"))
                continue
            blo, bhi = ref_mb
            W = np.array(cw[ni], dtype=np.float64).reshape(4, 4).T
            xs, ys, zs = [blo[0], bhi[0]], [blo[1], bhi[1]], [blo[2], bhi[2]]
            pts = np.array([(W @ np.array([x, y, z, 1.0]))[:3] for x in xs for y in ys for z in zs])
            ok_ab, msg_ab = compare_arrays(
                sn["aabb"][0] + sn["aabb"][1],
                pts.min(axis=0).tolist() + pts.max(axis=0).tolist(),
                rtol=1e-4, atol=1e-4,
            )
            if not ok_ab:
                fails.append((rel, "TRANSFORM_AABB", f"node[{ni}]: {msg_ab}"))
            else:
                axes["transform_aabb_ok"] += 1

    if checked == 0:
        fails.append(("<global>", "ZERO_CHECKED", "0 models were numerically verified"))

    print("\n=== Numeric Differential Oracle Summary ===")
    print(f"Models checked: {checked}  (skipped placeholder: {skipped_placeholder})")
    for k, v in sorted(axes.items()):
        print(f"  {k:28s}: {v}")
    print(f"cgltf_validate() nonzero on {len(cgltf_val_diffs)} files (informational, e.g. newer KHR_* exts):")
    for rel, code in cgltf_val_diffs[:10]:
        print(f"  CGLTF_VAL {rel}: res={code}")
    print(f"\nTotal numeric FAILs: {len(fails)}")
    for rel, kind, msg in fails[:40]:
        print(f"  FAIL {rel} [{kind}] -> {msg}")

    if args.out_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump(
                {"checked": checked, "total_inputs": len(paths), "skipped_placeholder": skipped_placeholder, "axes": dict(axes), "fails": fails, "cgltf_val_diffs": cgltf_val_diffs},
                f, indent=2,
            )
        print("Wrote:", args.out_json)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
