#!/usr/bin/env python3
"""Differential oracle comparing blood-gltf against official Khronos gltf-validator & suites."""
import argparse
import glob
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
VALID_CLI_RCS = {0, 1, 3}
INFRA_KINDS = {"CRASH", "IoError", "EMPTY"}

TYPED_KHR_EXTS = {
    "KHR_texture_transform",
    "KHR_lights_punctual",
    "KHR_node_visibility",
    "KHR_mesh_quantization",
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
}

BUILD_EXCLUDES = {
    ".git",
    ".github",
    "testdata",
    ".blood",
    "conformance",
    "bench",
    "gltf_bench.blood",
    "blood-lint.json",
    "README.md",
    "LICENSE",
    "AGENTS.md",
    "conformance-report.json",
    "benchmark-report.json",
    "__pycache__",
    "node_modules",
}


def blood_env() -> dict[str, str]:
    env = os.environ.copy()
    local_bin = os.path.expanduser("~/.blood/bin")
    if os.path.isdir(local_bin):
        env["PATH"] = local_bin + os.pathsep + env.get("PATH", "")
    return env


def normalize_kind(kind: str | None) -> str:
    if not kind:
        return ""
    return kind.removeprefix("Kind.")


def is_infra_failure(b: dict) -> bool:
    return (
        b.get("_rc") not in VALID_CLI_RCS
        or normalize_kind(b.get("kind")) in INFRA_KINDS
    )


def stage_workspace(repo_root: str, work_dir: str, subdir_name: str, member_src: str, member_name: str) -> str:
    abs_repo = os.path.abspath(repo_root)
    abs_work = os.path.abspath(work_dir)
    if os.path.commonpath([abs_repo, abs_work]) == abs_repo:
        print(f"ERROR: work_dir ({abs_work}) must not be inside repo_root ({abs_repo})", file=sys.stderr)
        sys.exit(2)
    build_root = os.path.join(abs_work, subdir_name)
    if os.path.exists(build_root):
        shutil.rmtree(build_root)
    gltf_dst = os.path.join(build_root, "gltf")
    member_dst = os.path.join(build_root, member_name)
    os.makedirs(gltf_dst, exist_ok=True)
    for entry in os.listdir(abs_repo):
        if entry in BUILD_EXCLUDES:
            continue
        src_p = os.path.join(abs_repo, entry)
        dst_p = os.path.join(gltf_dst, entry)
        if os.path.isdir(src_p):
            shutil.copytree(src_p, dst_p)
        else:
            shutil.copy2(src_p, dst_p)
    shutil.copytree(member_src, member_dst)
    pkg_p = os.path.join(gltf_dst, "package.blood")
    with open(pkg_p, "r", encoding="utf-8") as f:
        pkg_txt = f.read()
    m = re.search(r'^\s*toolchain:\s*"([^"]+)"\s*\n', pkg_txt, re.M)
    tc_line = f'    toolchain: "{m.group(1)}"\n' if m else ""
    if m:
        with open(pkg_p, "w", encoding="utf-8") as f:
            f.write(pkg_txt[:m.start()] + pkg_txt[m.end():])
    with open(os.path.join(build_root, "workspace.blood"), "w", encoding="utf-8") as f:
        f.write(f'Workspace {{\n    members: ["gltf", "{member_name}"]\n{tc_line}}}\n')
    lock_src = os.path.join(abs_repo, "package.lock")
    if not os.path.isfile(lock_src):
        print(f"ERROR: missing package.lock in {abs_repo}", file=sys.stderr)
        sys.exit(2)
    shutil.copy2(lock_src, os.path.join(build_root, "package.lock"))
    return build_root


def fetch_workspace_deps(build_root: str) -> None:
    res = subprocess.run(
        ["blood", "pkg", "fetch"],
        cwd=build_root,
        env=blood_env(),
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        print("BLOOD PKG FETCH FAILED:\n", res.stdout, res.stderr, file=sys.stderr)
        sys.exit(2)


def build_oracle_cli(repo_root: str, work_dir: str, out_bin: str) -> str:
    build_root = stage_workspace(repo_root, work_dir, "oracle_build", os.path.join(SCRIPT_DIR, "cli"), "cli")
    fetch_workspace_deps(build_root)
    os.makedirs(os.path.dirname(os.path.abspath(out_bin)), exist_ok=True)
    res = subprocess.run(
        ["blood", "build", "gltf_oracle_cli.main", "--release", "-o", os.path.abspath(out_bin)],
        cwd=build_root,
        env=blood_env(),
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        print("BUILD FAILED:\n", res.stdout, res.stderr, file=sys.stderr)
        sys.exit(2)
    return os.path.abspath(out_bin)


def load_expected_diffs(path: str | None) -> dict[str, dict]:
    if not path:
        return {}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    diffs = data.get("diffs", {})
    if not isinstance(diffs, dict):
        raise ValueError(f"invalid expected_strictness_diffs format in {path}")
    for k, v in diffs.items():
        if not isinstance(v, dict) or not v.get("kind"):
            raise ValueError(f"expected_strictness_diffs entry {k!r} missing required 'kind'")
    return diffs


def run_validator(entries, validate_mjs: str, node_modules: str):
    env = os.environ.copy()
    env["VALIDATOR_NODE_MODULES"] = os.path.abspath(node_modules)
    res = subprocess.run(
        ["node", os.path.abspath(validate_mjs), "--node-modules", os.path.abspath(node_modules)],
        input=json.dumps(entries),
        capture_output=True,
        text=True,
        env=env,
    )
    if res.returncode != 0:
        print("VALIDATOR FAILED:\n", res.stdout, res.stderr, file=sys.stderr)
        sys.exit(2)
    return json.loads(res.stdout)


def run_blood(bin_path: str, path: str, rt_out: str | None = None, extra_flag: str | None = None):
    if extra_flag:
        cmd = [bin_path, extra_flag, path]
    else:
        cmd = [bin_path, path] + ([rt_out] if rt_out else [])
    res = subprocess.run(cmd, capture_output=True, text=True)
    lines = res.stdout.strip().splitlines()
    if not lines:
        return {
            "ok": False,
            "parse_ok": False,
            "kind": "CRASH",
            "msg": f"rc={res.returncode} empty stdout stderr={res.stderr[:200]}",
            "_rc": res.returncode,
        }
    try:
        data = json.loads(lines[-1])
        if not isinstance(data, dict):
            raise ValueError("top-level JSON is not an object")
    except (json.JSONDecodeError, ValueError):
        data = {
            "ok": False,
            "parse_ok": False,
            "kind": "CRASH",
            "msg": f"rc={res.returncode} stdout={res.stdout[:200]} stderr={res.stderr[:200]}",
        }
    data["_rc"] = res.returncode
    return data


def collect_models(base: str | None) -> list[str]:
    if not base or not os.path.exists(base):
        return []
    out = []
    for ext in ("*.gltf", "*.glb", "*.GLTF", "*.GLB"):
        out.extend(glob.glob(os.path.join(base, "**", ext), recursive=True))
    return sorted(set(out))


def read_doc_exts(path: str) -> set[str]:
    try:
        if path.lower().endswith(".glb"):
            with open(path, "rb") as f:
                raw = f.read()
            if len(raw) < 20:
                raise ValueError(f"GLB shorter than 20 bytes ({len(raw)})")
            jlen = struct.unpack_from("<I", raw, 12)[0]
            if 20 + jlen > len(raw):
                raise ValueError(f"GLB JSON chunk exceeds file size ({jlen})")
            doc = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
        else:
            with open(path, "r", encoding="utf-8") as f:
                doc = json.load(f)
        if not isinstance(doc, dict):
            raise ValueError("glTF root JSON is not an object")
        return set(doc.get("extensionsUsed", [])) | set(doc.get("extensionsRequired", []))
    except Exception as exc:
        raise RuntimeError(f"failed to parse extensions manifest from {path}: {exc}") from exc


def sample_variant(path: str) -> str:
    parts = path.split(os.sep)
    if "Models" in parts:
        idx = parts.index("Models")
        if idx + 2 < len(parts):
            return parts[idx + 2]
    return "bundled"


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


def diff_digests(d1, d2):
    if d1 is None or d2 is None:
        return ["missing_digest"]
    diffs = []
    for k in sorted(set(d1.keys()) | set(d2.keys())):
        if d1.get(k) != d2.get(k):
            diffs.append(f"{k}:{d1.get(k)}!={d2.get(k)}")
    return diffs


def evaluate_suite(
    name: str,
    paths: list[str],
    bin_path: str,
    validate_mjs: str,
    node_modules: str,
    base_dirs: list[str],
    mode: str = "match",
    check_roundtrip: bool = False,
    semantic_diff: bool = False,
    expected_diffs: dict[str, dict] | None = None,
    max_fail_show: int = 25,
):
    if not paths:
        print(f"\n=== {name}: 0 files found! (ERROR) ===")
        return {
            "name": name,
            "passed": 0,
            "failed": 0,
            "unexpected_failed": 0,
            "infra_failed": 0,
            "expected_strictness_diffs": [],
            "false_accepts": [],
            "skipped": 0,
            "total": 0,
            "failures": [],
            "variants": {},
            "rt_passed": 0,
            "rt_failed": 0,
            "rt_total": 0,
            "rt_failures": [],
            "sem_failed": 0,
            "empty_suite": True,
        }

    expected_diffs = expected_diffs or {}
    val = run_validator(paths, validate_mjs, node_modules)
    passed = 0
    skipped = 0
    failed = []
    expected_hits = []
    false_accepts = []
    infra_failed = 0
    rt_entries = []
    rt_meta = {}
    sem_failures = []
    reason_counts = Counter()
    variant_stats = defaultdict(lambda: [0, 0])

    with tempfile.TemporaryDirectory() as tmp:
        for idx, p in enumerate(paths):
            ext = ".glb" if p.lower().endswith(".glb") else ".gltf"
            rt_file = os.path.join(tmp, f"rt_{idx}{ext}") if check_roundtrip else None
            b = run_blood(bin_path, p, rt_file)
            v = val[p]
            rel = rel_for(p, base_dirs)
            var = sample_variant(p)
            kind_short = normalize_kind(b.get("kind"))
            infra_bad = is_infra_failure(b)

            ok = False
            reason = None
            is_false_accept = False
            if infra_bad:
                infra_failed += 1
                reason = f"INFRA_FAIL rc={b.get('_rc')} {b.get('kind','')}: {b.get('msg','')[:90]}"
            elif mode == "expect_ok":
                if not v["ok"]:
                    skipped += 1
                    continue
                if b.get("ok"):
                    ok = True
                else:
                    reason = f"parse_ok={b.get('parse_ok')} {b.get('kind')}: {b.get('msg','')[:90]}"
            elif mode == "expect_fail":
                if v["ok"]:
                    skipped += 1
                    continue
                if not b.get("ok"):
                    ok = True
                else:
                    is_false_accept = True
                    reason = f"ACCEPTED (val codes: {v['codes'][:4]})"
            else:
                if b.get("ok") == v["ok"]:
                    ok = True
                else:
                    if b.get("ok") and not v["ok"]:
                        is_false_accept = True
                    reason = f"blood_ok={b.get('ok')} val_ok={v['ok']} parse_ok={b.get('parse_ok')} {b.get('kind','')}: {b.get('msg','')[:80]} val={v['codes'][:3]}"

            if ok:
                passed += 1
                variant_stats[var][0] += 1
                if rt_file and b.get("ok"):
                    if not b.get("rt_ok") or not os.path.exists(rt_file):
                        passed -= 1
                        variant_stats[var][0] -= 1
                        variant_stats[var][1] += 1
                        r = f"RT_ENCODE_FAIL: {b.get('rt_err','')[:80]}"
                        reason_counts[r] += 1
                        failed.append({"file": rel, "reason": r, "val_codes": v["codes"], "blood": b, "expected": False, "false_accept": False, "infra": False})
                    else:
                        rt_entries.append({"path": rt_file, "baseDir": os.path.dirname(os.path.abspath(p))})
                        rt_meta[rt_file] = (rel, b.get("digest"), b.get("rt_digest"), var)
            else:
                exp_entry = expected_diffs.get(rel)
                is_expected = (
                    (not infra_bad)
                    and (not is_false_accept)
                    and (mode == "match")
                    and (exp_entry is not None)
                    and (not b.get("ok"))
                    and v["ok"]
                    and (kind_short == exp_entry["kind"])
                )
                if exp_entry is not None and not is_expected and not infra_bad and not is_false_accept and mode == "match":
                    reason = f"STRICTNESS_KIND_MISMATCH got={kind_short} want={exp_entry['kind']} ({b.get('msg','')[:80]})"
                if is_false_accept:
                    false_accepts.append({"file": rel, "reason": reason, "val_codes": v["codes"]})
                if is_expected:
                    expected_hits.append({"file": rel, "kind": kind_short, "msg": b.get("msg", "")})
                else:
                    variant_stats[var][1] += 1
                    reason_counts[reason] += 1
                failed.append({
                    "file": rel,
                    "reason": reason,
                    "val_codes": v["codes"],
                    "blood": {"ok": b.get("ok"), "parse_ok": b.get("parse_ok"), "kind": b.get("kind"), "msg": b.get("msg", ""), "rc": b.get("_rc")},
                    "expected": is_expected,
                    "false_accept": is_false_accept,
                    "infra": infra_bad,
                })

        rt_passed = 0
        rt_failed = []
        if rt_entries:
            rt_val = run_validator(rt_entries, validate_mjs, node_modules)
            for entry in rt_entries:
                rtf = entry["path"]
                rel, d1, d2, _var = rt_meta[rtf]
                rv = rt_val[rtf]
                sdiff = diff_digests(d1, d2) if semantic_diff else []
                if rv["ok"] and not sdiff:
                    rt_passed += 1
                else:
                    if sdiff:
                        sem_failures.append({"file": rel, "diffs": sdiff})
                    rt_failed.append({"file": rel, "codes": rv["codes"][:5], "sem_diffs": sdiff})

    unexpected = [f for f in failed if not f["expected"]]
    total = passed + len(failed)
    print(
        f"\n=== {name}: {passed}/{total} MATCH "
        f"({len(expected_hits)} expected strictness diffs, {len(unexpected)} unexpected FAIL, "
        f"{len(false_accepts)} false_accept, {infra_failed} infra_fail, {skipped} skipped_by_validator) ==="
    )
    if len(variant_stats) > 1:
        print("By variant:")
        for var, (vp, vf) in sorted(variant_stats.items()):
            print(f"  {var:30s}: {vp:3d}/{vp+vf:3d} PASS ({vf} FAIL)")
    if reason_counts:
        print("Unexpected failure buckets:")
        for reason, cnt in reason_counts.most_common(15):
            print(f"  {cnt:3d}x {reason}")
    if unexpected:
        print(f"Unexpected failures (showing up to {max_fail_show}):")
        for f in unexpected[:max_fail_show]:
            print(f"  FAIL {f['file']} -> {f['reason']}")
    if rt_entries:
        print(f"  Round-trip -> gltf-validator (+semantic={semantic_diff}): {rt_passed}/{len(rt_entries)} PASS ({len(rt_failed)} FAIL, sem_fail={len(sem_failures)})")
        for rf in rt_failed[:max_fail_show]:
            print(f"    RT_FAIL {rf['file']} -> val={rf['codes']} sem={rf['sem_diffs']}")

    return {
        "name": name,
        "passed": passed,
        "failed": len(failed),
        "unexpected_failed": len(unexpected),
        "infra_failed": infra_failed,
        "expected_strictness_diffs": expected_hits,
        "false_accepts": false_accepts,
        "skipped": skipped,
        "total": total,
        "failures": failed,
        "variants": dict(variant_stats),
        "rt_passed": rt_passed,
        "rt_failed": len(rt_failed),
        "rt_total": len(rt_entries),
        "rt_failures": rt_failed,
        "sem_failed": len(sem_failures),
        "empty_suite": total == 0,
    }


def evaluate_draco(samples_dir: str, bin_path: str, max_fail_show: int = 25):
    all_models = collect_models(samples_dir)
    draco_models = [p for p in all_models if "KHR_draco_mesh_compression" in read_doc_exts(p)]
    if not draco_models:
        print("\n=== Draco (KHR_draco_mesh_compression): 0 models found! (ERROR) ===")
        return {"name": "Draco (KHR_draco_mesh_compression)", "passed": 0, "failed": 0, "total": 0, "failures": [], "empty_suite": True}
    passed = 0
    failed = []
    prims_total = 0
    pos_total = 0
    idx_total = 0
    for p in draco_models:
        res = run_blood(bin_path, p, extra_flag="--verify-draco")
        rel = rel_for(p, [samples_dir])
        dp = int(res.get("draco_prims", 0))
        pp = int(res.get("primitives_with_pos", 0))
        tp = int(res.get("total_positions", 0))
        ti = int(res.get("total_indices", 0))
        rt_ok = bool(res.get("roundtrip_ok"))
        if res.get("ok") and res.get("_rc") == 0 and not is_infra_failure(res) and dp > 0 and pp >= dp and tp > 0 and rt_ok:
            passed += 1
            prims_total += dp
            pos_total += tp
            idx_total += ti
        else:
            failed.append({"file": rel, "kind": res.get("kind", ""), "msg": res.get("msg", ""), "draco_prims": dp, "total_positions": tp, "roundtrip_ok": rt_ok})
    total = len(draco_models)
    print(f"\n=== Draco (KHR_draco_mesh_compression): {passed}/{total} PASS ({len(failed)} FAIL, {prims_total} prims, {pos_total} positions, {idx_total} indices) ===")
    for f in failed[:max_fail_show]:
        print(f"  FAIL {f['file']} -> {f['kind']}: {f['msg']} (prims={f['draco_prims']} pos={f['total_positions']} rt={f['roundtrip_ok']})")
    return {
        "name": "Draco (KHR_draco_mesh_compression)",
        "passed": passed,
        "failed": len(failed),
        "unexpected_failed": len(failed),
        "total": total,
        "draco_prims": prims_total,
        "total_positions": pos_total,
        "total_indices": idx_total,
        "failures": failed,
        "empty_suite": False,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Differential oracle for blood-gltf.")
    ap.add_argument("--repo-root", default=os.path.abspath(os.path.join(SCRIPT_DIR, "..", "..")))
    ap.add_argument("--samples-dir", default=None, help="Path to glTF-Sample-Assets/Models")
    ap.add_argument("--asset-gen-dir", default=None, help="Path to glTF-Asset-Generator/Output")
    ap.add_argument("--validator-test-dir", default=None, help="Path to glTF-Validator/test")
    ap.add_argument("--validator-node-modules", default=None, help="Path to node_modules containing gltf-validator")
    ap.add_argument("--validate-mjs", default=os.path.join(SCRIPT_DIR, "validate.mjs"))
    ap.add_argument("--expected-diffs", default=os.path.join(SCRIPT_DIR, "expected_strictness_diffs.json"))
    ap.add_argument("--blood-cli", default=None, help="Path to prebuilt gltf_oracle_cli binary")
    ap.add_argument("--work-dir", default=None, help="Working directory for building gltf_oracle_cli")
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--asset-generator", action="store_true")
    ap.add_argument("--full-samples", action="store_true")
    ap.add_argument("--validator-tests", action="store_true")
    ap.add_argument("--draco-tests", action="store_true")
    ap.add_argument("--roundtrip-validate", action="store_true")
    ap.add_argument("--semantic-diff", action="store_true")
    ap.add_argument("--max-fail", type=int, default=25)
    ap.add_argument("--report-json", type=str, default=None)
    args = ap.parse_args()

    if not (args.asset_generator or args.full_samples or args.validator_tests or args.draco_tests):
        print("ERROR: no suites selected (pass one or more of --asset-generator, --full-samples, --validator-tests, --draco-tests)", file=sys.stderr)
        sys.exit(2)

    needs_validator = args.asset_generator or args.full_samples or args.validator_tests
    if needs_validator and not args.validator_node_modules:
        print("ERROR: --validator-node-modules is required", file=sys.stderr)
        sys.exit(2)

    temp_ctx = None
    work_dir = args.work_dir
    if not work_dir:
        temp_ctx = tempfile.TemporaryDirectory(prefix="blood_gltf_oracle_")
        work_dir = temp_ctx.name

    try:
        bin_path = args.blood_cli or os.path.join(work_dir, "gltf_oracle_cli")
        if not args.no_build or not os.path.isfile(bin_path):
            print("Building gltf_oracle_cli from live repo root...")
            bin_path = build_oracle_cli(os.path.abspath(args.repo_root), work_dir, bin_path)

        expected_diffs = load_expected_diffs(args.expected_diffs)
        results = []
        hard_fail = False
        matched_expected_files = set()

        if args.asset_generator:
            if not args.asset_gen_dir or not os.path.isdir(args.asset_gen_dir):
                print(f"ERROR: --asset-gen-dir missing: {args.asset_gen_dir}", file=sys.stderr)
                sys.exit(2)
            pos = collect_models(os.path.join(args.asset_gen_dir, "Positive"))
            neg = collect_models(os.path.join(args.asset_gen_dir, "Negative"))
            r1 = evaluate_suite(
                "AssetGen Positive", pos, bin_path, args.validate_mjs, args.validator_node_modules,
                [args.asset_gen_dir], mode="expect_ok", max_fail_show=args.max_fail,
            )
            r2 = evaluate_suite(
                "AssetGen Negative", neg, bin_path, args.validate_mjs, args.validator_node_modules,
                [args.asset_gen_dir], mode="expect_fail", max_fail_show=args.max_fail,
            )
            results.extend([r1, r2])
            if r1["empty_suite"] or r1["unexpected_failed"] > 0 or r1["false_accepts"] or r1["infra_failed"] > 0:
                hard_fail = True
            if r2["empty_suite"] or r2["unexpected_failed"] > 0 or r2["false_accepts"] or r2["infra_failed"] > 0:
                hard_fail = True

        if args.full_samples:
            if not args.samples_dir or not os.path.isdir(args.samples_dir):
                print(f"ERROR: --samples-dir missing: {args.samples_dir}", file=sys.stderr)
                sys.exit(2)
            bundled_dir = os.path.join(os.path.abspath(args.repo_root), "testdata")
            sample_paths = collect_models(args.samples_dir)
            paths = collect_models(bundled_dir) + sample_paths
            meshopt_rels = {
                rel_for(p, [args.samples_dir, args.repo_root])
                for p in sample_paths
                if ("EXT_meshopt_compression" in read_doc_exts(p) or "KHR_meshopt_compression" in read_doc_exts(p))
            }
            r3 = evaluate_suite(
                "Sample-Assets (Full)", paths, bin_path, args.validate_mjs, args.validator_node_modules,
                [args.samples_dir, args.repo_root], mode="match",
                check_roundtrip=args.roundtrip_validate, semantic_diff=args.semantic_diff,
                max_fail_show=args.max_fail,
            )
            failed_meshopt = [f["file"] for f in r3["failures"] if f["file"] in meshopt_rels]
            r3["meshopt_models"] = {"total": len(meshopt_rels), "passed": len(meshopt_rels) - len(failed_meshopt), "failed": len(failed_meshopt)}
            results.append(r3)
            if r3["empty_suite"] or r3["unexpected_failed"] > 0 or r3["false_accepts"] or r3["infra_failed"] > 0 or r3["rt_failed"] > 0 or r3["sem_failed"] > 0:
                hard_fail = True

        if args.validator_tests:
            if not args.validator_test_dir or not os.path.isdir(args.validator_test_dir):
                print(f"ERROR: --validator-test-dir missing: {args.validator_test_dir}", file=sys.stderr)
                sys.exit(2)
            val_root = os.path.abspath(args.validator_test_dir)
            base_paths = collect_models(os.path.join(val_root, "base"))
            rb = evaluate_suite(
                "glTF-Validator test/base", base_paths, bin_path, args.validate_mjs, args.validator_node_modules,
                [val_root], mode="match", expected_diffs=expected_diffs, max_fail_show=args.max_fail,
            )
            ext_root = os.path.join(val_root, "ext")
            typed_paths = []
            other_paths = []
            if os.path.isdir(ext_root):
                for entry in sorted(os.listdir(ext_root)):
                    sub = os.path.join(ext_root, entry)
                    if not os.path.isdir(sub):
                        continue
                    if entry in TYPED_KHR_EXTS:
                        typed_paths.extend(collect_models(sub))
                    else:
                        other_paths.extend(collect_models(sub))
            rt_ext = evaluate_suite(
                "glTF-Validator test/ext (16 typed KHR_*)", sorted(typed_paths), bin_path, args.validate_mjs,
                args.validator_node_modules, [val_root], mode="match", expected_diffs=expected_diffs, max_fail_show=args.max_fail,
            )
            ro_ext = evaluate_suite(
                "glTF-Validator test/ext (other 6 exts)", sorted(other_paths), bin_path, args.validate_mjs,
                args.validator_node_modules, [val_root], mode="match", expected_diffs=expected_diffs, max_fail_show=args.max_fail,
            )
            results.extend([rb, rt_ext, ro_ext])
            for sr in (rb, rt_ext, ro_ext):
                for hit in sr["expected_strictness_diffs"]:
                    matched_expected_files.add(hit["file"])
                if sr["empty_suite"] or sr["unexpected_failed"] > 0 or sr["false_accepts"] or sr["infra_failed"] > 0:
                    hard_fail = True
            stale = sorted(set(expected_diffs.keys()) - matched_expected_files)
            if stale:
                print(f"\nNOTE: {len(stale)} expected strictness diffs no longer triggered (now match validator): {stale}")
            results.append({
                "name": "_strictness_diff_summary",
                "expected_total": len(expected_diffs),
                "matched": len(matched_expected_files),
                "stale_expected_diffs": stale,
            })

        if args.draco_tests:
            if not args.samples_dir or not os.path.isdir(args.samples_dir):
                print(f"ERROR: --samples-dir missing: {args.samples_dir}", file=sys.stderr)
                sys.exit(2)
            rd = evaluate_draco(args.samples_dir, bin_path, max_fail_show=args.max_fail)
            results.append(rd)
            if rd["empty_suite"] or rd["failed"] > 0:
                hard_fail = True

        if args.report_json:
            os.makedirs(os.path.dirname(os.path.abspath(args.report_json)), exist_ok=True)
            with open(args.report_json, "w", encoding="utf-8") as f:
                json.dump(results, f, indent=2)
            print(f"\nWrote JSON report: {args.report_json}")

        sys.exit(1 if hard_fail else 0)
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


if __name__ == "__main__":
    main()
