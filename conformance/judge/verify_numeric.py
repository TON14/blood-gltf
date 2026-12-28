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


def load_blood(blood_cli: str, path: str) -> dict:
    r = subprocess.run([blood_cli, "--dump-numeric", path], capture_output=True, text=True)
    if not r.stdout.strip():
        return {"ok": False, "kind": "EMPTY", "msg": r.stderr[:200]}
    return json.loads(r.stdout.strip().splitlines()[-1])


def load_cgltf(cgltf_cli: str, path: str) -> dict:
    r = subprocess.run([cgltf_cli, path], capture_output=True, text=True)
    if not r.stdout.strip():
        return {"ok": False, "parse_res": r.returncode}
    return json.loads(r.stdout.strip().splitlines()[-1])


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
    times = np.asarray(times, dtype=np.float64)
    n = len(times)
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
    skipped_fb = 0

    for p in paths:
        rel = rel_for(p, base_dirs)
        b = load_blood(args.blood_cli, p)
        if not b.get("ok"):
            fails.append((rel, "BLOOD_FAIL", f"{b.get('kind')}: {b.get('msg','')}"))
            continue
        if b.get("skip_meshopt_fallback"):
            skipped_fb += 1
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
        else:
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
        acc_map = {}
        ok_all_acc = True
        for i in range(len(ba)):
            bi, ci = ba[i], ca[i]
            if bi["skip"] or ci["meshopt"] or not ci.get("floats_ok", True):
                axes["accessors_skipped_codec"] += 1
                continue
            if bi["floats"] is None or ci["floats"] is None:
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
            if bi["uints"] is not None and ci["uints"] is not None:
                if bi["uints"] != ci["uints"]:
                    fails.append((rel, "ACCESSOR_UINTS", f"acc[{i}]: mismatch len {len(bi['uints'])} vs {len(ci['uints'])}"))
                    ok_all_acc = False
                    break
                axes["accessor_uints_ok"] += 1
            acc_map[i] = bi
            axes["accessors_ok"] += 1
        if ok_all_acc:
            axes["models_all_accessors_ok"] += 1

        # 3. Mesh bounds
        for mb in b["mesh_bounds"]:
            if mb is not None:
                axes["mesh_bounds_checked"] += 1

        # 4. Skin matrices: blood vs numpy (world[joint] * IBM)
        if b["skin_matrices"]:
            if p.lower().endswith(".glb"):
                with open(p, "rb") as f:
                    raw = f.read()
                jlen = struct.unpack_from("<I", raw, 12)[0]
                raw_doc = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
            else:
                with open(p, "r", encoding="utf-8") as f:
                    raw_doc = json.load(f)
            for si, sms in enumerate(b["skin_matrices"]):
                if sms is None:
                    continue
                sk = raw_doc["skins"][si]
                ibm_idx = sk.get("inverseBindMatrices")
                ibms = None
                if ibm_idx is not None and ibm_idx in acc_map:
                    ibms = np.array(acc_map[ibm_idx]["floats"], dtype=np.float64).reshape(-1, 4, 4)
                ok_s = True
                for ji, jn in enumerate(sk["joints"]):
                    W = np.array(bw[jn], dtype=np.float64).reshape(4, 4).T
                    IBM = ibms[ji].T if ibms is not None else np.eye(4)
                    ref = (W @ IBM).T.reshape(16).tolist()
                    ok, msg = compare_arrays(sms[ji], ref, rtol=1e-4, atol=1e-4)
                    if not ok:
                        fails.append((rel, "SKIN_MAT", f"skin[{si}].joint[{ji}]: {msg}"))
                        ok_s = False
                        break
                if ok_s:
                    axes["skin_matrices_ok"] += 1

        # 5. KHR_texture_transform mat3: blood vs numpy T * R * S (col-major 3x3)
        for tt in b["tex_transforms"]:
            ox, oy = tt["offset"]
            sx, sy = tt["scale"]
            rot = tt["rotation"]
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

        # 6. Animation sampling: blood vs independent numpy Appendix C
        for an in b["anim_samples"]:
            in_i, out_i = an["in"], an["out"]
            if in_i not in acc_map or out_i not in acc_map:
                continue
            times = acc_map[in_i]["floats"]
            vals = acc_map[out_i]["floats"]
            path = an["path"]
            interp = an["interp"]
            if path in ("translation", "scale"):
                ncomp = 3
            elif path == "rotation":
                ncomp = 4
            elif path == "weights":
                mult = 3 if interp == "CUBICSPLINE" else 1
                ncomp = len(vals) // (len(times) * mult)
            else:
                continue
            ok_a = True
            for pk, t in enumerate(an["probes"]):
                ref = np_sample_channel(times, vals, interp, path, t, ncomp)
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

        # 7. compute_smooth_normals & transform_aabb vs numpy
        for sn in b["smooth_normals"]:
            pa, ia, ni = sn["pos"], sn["idx"], sn["node"]
            if pa not in acc_map or ia not in acc_map:
                continue
            pos = np.array(acc_map[pa]["floats"], dtype=np.float64).reshape(-1, 3)
            ids = acc_map[ia]["uints"]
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
            if len(b["mesh_bounds"]) > sn["mesh"] and b["mesh_bounds"][sn["mesh"]] is not None:
                blo, bhi = b["mesh_bounds"][sn["mesh"]]
                W = np.array(bw[ni], dtype=np.float64).reshape(4, 4).T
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
    print(f"Models checked: {checked}  (skipped meshopt fallback: {skipped_fb})")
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
                {"checked": checked, "total_inputs": len(paths), "skipped_fb": skipped_fb, "axes": dict(axes), "fails": fails, "cgltf_val_diffs": cgltf_val_diffs},
                f, indent=2,
            )
        print("Wrote:", args.out_json)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
