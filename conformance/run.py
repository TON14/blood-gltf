#!/usr/bin/env python3
"""One-command orchestrator for the full blood-gltf differential conformance suite."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

CONFORMANCE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO_ROOT = os.path.abspath(os.path.join(CONFORMANCE_DIR, ".."))
JUDGE_DIR = os.path.join(CONFORMANCE_DIR, "judge")
PINNED_PATH = os.path.join(CONFORMANCE_DIR, "pinned-commits.json")
EXPECTED_DIFFS_PATH = os.path.join(JUDGE_DIR, "expected_strictness_diffs.json")
CGLTF_DUMP_C = os.path.join(CONFORMANCE_DIR, "cgltf_ref", "cgltf_dump.c")


def run_cmd(cmd: list[str], cwd: str | None = None, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess:
    print(f"+ {' '.join(cmd)}", flush=True)
    return subprocess.run(cmd, cwd=cwd, env=env, check=check)


def blood_env() -> dict[str, str]:
    env = os.environ.copy()
    local_bin = os.path.expanduser("~/.blood/bin")
    if os.path.isdir(local_bin):
        env["PATH"] = local_bin + os.pathsep + env.get("PATH", "")
    return env


def git_head(path: str) -> str | None:
    if not os.path.isdir(os.path.join(path, ".git")):
        return None
    r = subprocess.run(["git", "-C", path, "rev-parse", "HEAD"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def sparse_paths_ready(dst: str, sparse_paths: list[str]) -> bool:
    for sp in sparse_paths:
        p = os.path.join(dst, sp)
        if os.path.isdir(p):
            with os.scandir(p) as it:
                if not any(it):
                    return False
        elif os.path.isfile(p):
            if os.path.getsize(p) == 0:
                return False
        else:
            return False
    return True


def fetch_git_sparse(name: str, url: str, commit: str, sparse_paths: list[str], dst: str, sparse_kind: str = "dir") -> None:
    cur = git_head(dst)
    if cur == commit and sparse_paths_ready(dst, sparse_paths):
        print(f"Reusing cached {name} @ {commit[:12]}", flush=True)
        return
    if os.path.exists(dst):
        shutil.rmtree(dst)
    os.makedirs(dst, exist_ok=True)
    print(f"Fetching {name} @ {commit[:12]} (sparse={sparse_paths})...", flush=True)
    run_cmd(["git", "init", "-q", dst])
    run_cmd(["git", "-C", dst, "remote", "add", "origin", url])
    if sparse_paths:
        patterns = []
        for sp in sparse_paths:
            sp_clean = sp.strip("/")
            # Explicit sparse_kind avoids misclassifying directory basenames containing '.'.
            patterns.append(f"/{sp_clean}" if sparse_kind == "file" else f"/{sp_clean}/")
        run_cmd(["git", "-C", dst, "sparse-checkout", "set", "--no-cone", *patterns])
    run_cmd(["git", "-C", dst, "fetch", "--depth", "1", "--filter=blob:none", "origin", commit])
    run_cmd(["git", "-C", dst, "checkout", "-q", "--detach", "FETCH_HEAD"])
    got = git_head(dst)
    if got != commit:
        raise RuntimeError(f"{name}: checked out {got}, expected {commit}")
    if not sparse_paths_ready(dst, sparse_paths):
        raise RuntimeError(f"{name}: sparse paths missing or empty: {sparse_paths}")


def fetch_validator_npm(pkg: str, version: str, dst: str) -> str:
    pkg_json = os.path.join(dst, "node_modules", pkg, "package.json")
    entry = os.path.join(dst, "node_modules", pkg, "index.js")
    if os.path.isfile(pkg_json) and os.path.isfile(entry):
        with open(pkg_json, "r", encoding="utf-8") as f:
            installed = json.load(f).get("version")
        if installed == version:
            print(f"Reusing cached npm {pkg}@{version}", flush=True)
            return os.path.join(dst, "node_modules")
    os.makedirs(dst, exist_ok=True)
    print(f"Installing npm {pkg}@{version} into {dst}...", flush=True)
    run_cmd(["npm", "install", "--no-save", "--prefix", dst, f"{pkg}@{version}"])
    return os.path.join(dst, "node_modules")


def render_summary(report: dict) -> str:
    lines = [
        "## blood-gltf Conformance Report",
        "",
        f"- **Overall status:** {'PASS' if report['overall_ok'] else 'FAIL'}",
        f"- **Repo commit:** `{report.get('repo_commit') or 'unknown'}`",
        f"- **Blood toolchain:** `{report.get('blood_version') or 'unknown'}`",
        f"- **Validator:** `gltf-validator {report['validator_version']}`",
        "",
        "| Suite | Result | Details |",
        "|---|---|---|",
    ]
    for s in report.get("oracle", []):
        name = s.get("name", "")
        if name == "_strictness_diff_summary":
            continue
        if name == "Draco (KHR_draco_mesh_compression)":
            st = f"{s['passed']}/{s['total']} PASS" if s["failed"] == 0 and s["total"] > 0 else f"{s['passed']}/{s['total']} ({s['failed']} FAIL)"
            lines.append(f"| {name} | {st} | {s.get('draco_prims', 0)} primitives, {s.get('total_positions', 0)} positions, {s.get('total_indices', 0)} indices |")
            continue
        tot = s.get("total", 0)
        passed = s.get("passed", 0)
        exp = len(s.get("expected_strictness_diffs", []))
        unexp = s.get("unexpected_failed", 0)
        fa = len(s.get("false_accepts", []))
        skip = s.get("skipped", 0)
        detail_parts = []
        if exp:
            detail_parts.append(f"{exp} expected strictness diffs")
        if fa:
            detail_parts.append(f"{fa} FALSE ACCEPT")
        if unexp:
            detail_parts.append(f"{unexp} unexpected FAIL")
        if skip:
            detail_parts.append(f"{skip} skipped by validator")
        if s.get("rt_total", 0) > 0:
            detail_parts.append(f"round-trip {s['rt_passed']}/{s['rt_total']} (sem_fail={s['sem_failed']})")
        if "meshopt_models" in s:
            mo = s["meshopt_models"]
            detail_parts.append(f"meshopt models {mo['passed']}/{mo['total']}")
        lines.append(f"| {name} | {passed}/{tot} | {', '.join(detail_parts) or '0 FAIL'} |")

    num = report.get("numeric")
    if num:
        ax = num.get("axes", {})
        lines.append(
            f"| Numeric parity (vs `cgltf` & `numpy`) | {num['checked']} models ({len(num['fails'])} FAIL) | "
            f"accessors={ax.get('accessors_ok', 0)}, world_mats={ax.get('world_matrices_ok', 0)}, "
            f"skins={ax.get('skin_matrices_ok', 0)}, anims={ax.get('anim_channels_ok', 0)}, "
            f"tex_xform={ax.get('tex_transforms_ok', 0)}, normals={ax.get('smooth_normals_ok', 0)} |"
        )
    drt = report.get("deep_roundtrip")
    if drt:
        rt = drt["roundtrip"]
        cp = drt["code_parity"]["stats"]
        lines.append(
            f"| Deep value round-trip & idempotence | {rt['passed']}/{rt['total']} | "
            f"diffs={len(rt['val_diffs'])}, non_idempotent={len(rt['non_idempotent'])} |"
        )
        lines.append(
            f"| Error-code parity (`glTF-Validator`) | exact={cp.get('exact_code_match', 0)}, both_ok={cp.get('both_ok', 0)} | "
            f"known_strict={cp.get('known_strictness_diff', 0)}, unexp_strict={cp.get('unexpected_strictness_diff', 0)}, "
            f"false_accept={cp.get('false_accept', 0)}, wrong_reason={cp.get('wrong_reason_fail', 0)}, "
            f"unmapped={cp.get('unmapped_code_both_reject', 0)} |"
        )
    fz = report.get("fuzz")
    if fz:
        bomb_pass = sum(1 for b in fz["bombs"] if b[1] == "PASS")
        timeouts = sum(1 for b in fz["bombs"] if b[1] == "TIMEOUT")
        lines.append(f"| Resource bombs | {bomb_pass}/{len(fz['bombs'])} PASS | {timeouts} timeouts |")
        if fz.get("fuzz"):
            ff = fz["fuzz"]
            lines.append(
                f"| Structural fuzzing | {ff['cases']} cases ({ff['crashes']} crashes) | "
                f"seed={ff['seed']}, {ff['seconds']}s, accepted={ff['accepted']}, rejected={ff['rejected']} |"
            )
    bl = report.get("blender")
    if bl is not None:
        ok_b = sum(1 for r in bl if r.get("ok"))
        lines.append(f"| Blender round-trip parity | {ok_b}/{len(bl)} PASS | optional `--with-blender` |")

    strict_summary = next((s for s in report.get("oracle", []) if s.get("name") == "_strictness_diff_summary"), None)
    if strict_summary:
        total_false_accepts = sum(len(s.get("false_accepts", [])) for s in report.get("oracle", []) if s.get("name") != "_strictness_diff_summary")
        lines.extend([
            "",
            f"### Strictness Diffs ({strict_summary['matched']}/{strict_summary['expected_total']} documented diffs matched, {total_false_accepts} false accepts)",
        ])
        if strict_summary.get("stale_expected_diffs"):
            lines.append(f"- Stale expected diffs (now match validator): `{', '.join(strict_summary['stale_expected_diffs'])}`")
    lines.extend([
        "",
        "### Scope Notes",
        "- Byte-exact decompression parity against C++ `zeux/meshoptimizer v1.3` is not re-run by this harness (only schema/round-trip validation of `glTF-Meshopt*` sample models is included).",
        "- Blender import/render parity runs only when `--with-blender` is passed.",
        "",
    ])
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description="Run full blood-gltf differential conformance suite.")
    ap.add_argument("--repo-root", default=DEFAULT_REPO_ROOT)
    ap.add_argument("--fetch", action="store_true", help="Fetch pinned upstream corpora and gltf-validator into --cache-dir")
    ap.add_argument("--cache-dir", default=os.path.join(CONFORMANCE_DIR, ".cache"))
    ap.add_argument("--samples-dir", default=None)
    ap.add_argument("--asset-gen-dir", default=None)
    ap.add_argument("--validator-test-dir", default=None)
    ap.add_argument("--validator-node-modules", default=None)
    ap.add_argument("--cgltf-dir", default=None, help="Directory containing cgltf.h")
    ap.add_argument("--cgltf-cli", default=None, help="Prebuilt cgltf_dump binary")
    ap.add_argument("--synthetic-dir", default=None, help="Pre-generated synthetic fixtures dir")
    ap.add_argument("--blood-cli", default=None, help="Prebuilt gltf_oracle_cli binary")
    ap.add_argument("--work-dir", default=None, help="Keep build/intermediate files here instead of temp dir")
    ap.add_argument("--fuzz-cases", type=int, default=20000)
    ap.add_argument("--fuzz-seed", type=int, default=20261227)
    ap.add_argument("--fuzz-workers", type=int, default=min(8, os.cpu_count() or 4))
    ap.add_argument("--with-blender", action="store_true")
    ap.add_argument("--wasm-smoke-only", action="store_true", help="Build wasm32-unknown-unknown smoke cdylib and verify 0 imports")
    ap.add_argument("--wasm-out", default=None, help="Output path for --wasm-smoke-only .wasm file")
    ap.add_argument("--report", default=None, help="Write aggregated conformance-report.json")
    ap.add_argument("--summary", default=None, help="Write Markdown summary (e.g. $GITHUB_STEP_SUMMARY)")
    args = ap.parse_args()

    repo_root = os.path.abspath(args.repo_root)
    sys.path.insert(0, JUDGE_DIR)
    import run_oracle as ro_mod  # noqa: PLC0415

    if args.wasm_smoke_only:
        temp_ctx = tempfile.TemporaryDirectory(prefix="blood_gltf_wasm_")
        try:
            work_dir = os.path.abspath(args.work_dir) if args.work_dir else temp_ctx.name
            os.makedirs(work_dir, exist_ok=True)
            out_wasm = os.path.abspath(args.wasm_out) if args.wasm_out else os.path.join(work_dir, "gltf_smoke.wasm")
            ws = ro_mod.stage_workspace(repo_root, work_dir, "wasm_build", os.path.join(CONFORMANCE_DIR, "wasm_smoke"), "wasm_smoke")
            ro_mod.fetch_workspace_deps(ws)
            os.makedirs(os.path.dirname(out_wasm), exist_ok=True)
            run_cmd(
                ["blood", "build", "gltf_wasm_smoke", "--target", "wasm32-unknown-unknown", "--emit", "cdylib", "--release", "--opt", "z", "-o", out_wasm],
                cwd=ws,
                env=blood_env(),
            )
            run_cmd([sys.executable, os.path.join(CONFORMANCE_DIR, "check_wasm_imports.py"), "--require-export", "gltf_wasm_smoke", out_wasm])
        finally:
            temp_ctx.cleanup()
        return

    with open(PINNED_PATH, "r", encoding="utf-8") as f:
        pinned = json.load(f)
    upstreams = pinned["upstreams"]
    val_version = upstreams["glTF-Validator"]["npm_version"]

    cache_dir = os.path.abspath(args.cache_dir)

    if args.fetch:
        os.makedirs(cache_dir, exist_ok=True)
        for name, cfg in upstreams.items():
            if not cfg.get("fetch", False):
                continue
            fetch_git_sparse(
                name, cfg["url"], cfg["commit"], cfg.get("sparse_paths", []),
                os.path.join(cache_dir, name), cfg.get("sparse_kind", "dir"),
            )
        val_cfg = upstreams["glTF-Validator"]
        fetched_nm = fetch_validator_npm(val_cfg["npm_package"], val_cfg["npm_version"], os.path.join(cache_dir, "validator"))
        samples_dir = args.samples_dir or os.path.join(cache_dir, "glTF-Sample-Assets", "Models")
        asset_gen_dir = args.asset_gen_dir or os.path.join(cache_dir, "glTF-Asset-Generator", "Output")
        validator_test_dir = args.validator_test_dir or os.path.join(cache_dir, "glTF-Validator", "test")
        validator_nm = args.validator_node_modules or fetched_nm
        cgltf_dir = args.cgltf_dir or os.path.join(cache_dir, "cgltf")
    else:
        samples_dir = args.samples_dir
        asset_gen_dir = args.asset_gen_dir
        validator_test_dir = args.validator_test_dir
        validator_nm = args.validator_node_modules
        cgltf_dir = args.cgltf_dir

    for label, p in (
        ("--samples-dir", samples_dir),
        ("--asset-gen-dir", asset_gen_dir),
        ("--validator-test-dir", validator_test_dir),
        ("--validator-node-modules", validator_nm),
    ):
        if not p or not os.path.isdir(p):
            print(f"ERROR: {label} is required and must exist (got {p!r}); pass --fetch or explicit path.", file=sys.stderr)
            sys.exit(2)
    if not args.cgltf_cli and (not cgltf_dir or not os.path.isfile(os.path.join(cgltf_dir, "cgltf.h"))):
        print(f"ERROR: pass --cgltf-cli or --cgltf-dir containing cgltf.h (got {cgltf_dir!r})", file=sys.stderr)
        sys.exit(2)

    temp_ctx = None
    work_dir = os.path.abspath(args.work_dir) if args.work_dir else None
    if not work_dir:
        temp_ctx = tempfile.TemporaryDirectory(prefix="blood_gltf_conformance_")
        work_dir = temp_ctx.name
    os.makedirs(work_dir, exist_ok=True)

    try:
        # 1. Compile cgltf_dump if needed.
        cgltf_cli = os.path.abspath(args.cgltf_cli) if args.cgltf_cli else os.path.join(work_dir, "cgltf_dump")
        if not args.cgltf_cli:
            cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
            if not cc:
                print("ERROR: no C compiler found (cc/gcc/clang)", file=sys.stderr)
                sys.exit(2)
            run_cmd([cc, "-O2", f"-I{os.path.abspath(cgltf_dir)}", CGLTF_DUMP_C, "-lm", "-o", cgltf_cli])

        # 2. Generate synthetic fixtures if not provided.
        if args.synthetic_dir:
            synth_dir = os.path.abspath(args.synthetic_dir)
        else:
            synth_dir = os.path.join(work_dir, "synthetic")
            run_cmd([sys.executable, os.path.join(JUDGE_DIR, "synthetic_fixtures.py"), "--out-dir", synth_dir])

        # 3. Build gltf_oracle_cli from live repo root if not provided.
        if args.blood_cli:
            blood_cli = os.path.abspath(args.blood_cli)
        else:
            blood_cli = ro_mod.build_oracle_cli(repo_root, work_dir, os.path.join(work_dir, "gltf_oracle_cli"))

        # Collect version metadata.
        bver_proc = subprocess.run(["blood", "--version"], env=blood_env(), capture_output=True, text=True)
        blood_version = bver_proc.stdout.strip() if bver_proc.returncode == 0 else None
        repo_commit = git_head(repo_root)

        bundled_dir = os.path.join(repo_root, "testdata")
        oracle_json = os.path.join(work_dir, "oracle.json")
        numeric_json = os.path.join(work_dir, "numeric.json")
        deep_rt_json = os.path.join(work_dir, "deep_rt.json")
        fuzz_json = os.path.join(work_dir, "fuzz.json")
        blender_json = os.path.join(work_dir, "blender.json")
        for stale in (oracle_json, numeric_json, deep_rt_json, fuzz_json, blender_json):
            if os.path.exists(stale):
                os.unlink(stale)

        # 4. Differential oracle (AssetGen + Sample-Assets + round-trip + glTF-Validator + Draco).
        oracle_proc = run_cmd(
            [
                sys.executable, os.path.join(JUDGE_DIR, "run_oracle.py"),
                "--repo-root", repo_root,
                "--blood-cli", blood_cli,
                "--no-build",
                "--samples-dir", os.path.abspath(samples_dir),
                "--asset-gen-dir", os.path.abspath(asset_gen_dir),
                "--validator-test-dir", os.path.abspath(validator_test_dir),
                "--validator-node-modules", os.path.abspath(validator_nm),
                "--expected-diffs", EXPECTED_DIFFS_PATH,
                "--asset-generator",
                "--full-samples",
                "--validator-tests",
                "--draco-tests",
                "--roundtrip-validate",
                "--semantic-diff",
                "--report-json", oracle_json,
            ],
            check=False,
        )

        # 5. Numeric parity vs cgltf & numpy.
        numeric_proc = run_cmd(
            [
                sys.executable, os.path.join(JUDGE_DIR, "verify_numeric.py"),
                "--blood-cli", blood_cli,
                "--cgltf-cli", cgltf_cli,
                "--synthetic-dir", synth_dir,
                "--samples-dir", os.path.abspath(samples_dir),
                "--bundled-dir", bundled_dir,
                "--out-json", numeric_json,
            ],
            check=False,
        )

        # 6. Deep value round-trip, idempotence & exact error-code parity.
        deep_rt_proc = run_cmd(
            [
                sys.executable, os.path.join(JUDGE_DIR, "verify_deep_roundtrip.py"),
                "--blood-cli", blood_cli,
                "--synthetic-dir", synth_dir,
                "--samples-dir", os.path.abspath(samples_dir),
                "--bundled-dir", bundled_dir,
                "--validator-test-dir", os.path.abspath(validator_test_dir),
                "--validator-node-modules", os.path.abspath(validator_nm),
                "--expected-diffs", EXPECTED_DIFFS_PATH,
                "--out-json", deep_rt_json,
            ],
            check=False,
        )

        # 7. Resource bombs & structural fuzzing.
        fuzz_proc = run_cmd(
            [
                sys.executable, os.path.join(JUDGE_DIR, "fuzz_and_bombs.py"),
                "--blood-cli", blood_cli,
                "--samples-dir", os.path.abspath(samples_dir),
                "--synthetic-dir", synth_dir,
                "--crash-dir", os.path.join(work_dir, "crashes"),
                "--cases", str(args.fuzz_cases),
                "--seed", str(args.fuzz_seed),
                "--workers", str(args.fuzz_workers),
                "--out-json", fuzz_json,
            ],
            check=False,
        )

        # 8. Optional Blender round-trip check.
        blender_rc = 0
        blender_data = None
        if args.with_blender:
            bp = run_cmd(
                [
                    sys.executable, os.path.join(JUDGE_DIR, "blender_check.py"),
                    "--blood-cli", blood_cli,
                    "--samples-dir", os.path.abspath(samples_dir),
                    "--out-json", blender_json,
                ],
                check=False,
            )
            blender_rc = bp.returncode
            if os.path.isfile(blender_json):
                with open(blender_json, "r", encoding="utf-8") as f:
                    blender_data = json.load(f)

        def load_opt(path: str):
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
            return None

        overall_ok = (
            oracle_proc.returncode == 0
            and numeric_proc.returncode == 0
            and deep_rt_proc.returncode == 0
            and fuzz_proc.returncode == 0
            and blender_rc == 0
        )

        report = {
            "overall_ok": overall_ok,
            "repo_commit": repo_commit,
            "blood_version": blood_version,
            "validator_version": val_version,
            "pinned_commits": pinned,
            "exit_codes": {
                "oracle": oracle_proc.returncode,
                "numeric": numeric_proc.returncode,
                "deep_roundtrip": deep_rt_proc.returncode,
                "fuzz_and_bombs": fuzz_proc.returncode,
                "blender": blender_rc if args.with_blender else None,
            },
            "oracle": load_opt(oracle_json) or [],
            "numeric": load_opt(numeric_json),
            "deep_roundtrip": load_opt(deep_rt_json),
            "fuzz": load_opt(fuzz_json),
            "blender": blender_data,
        }

        if args.report:
            os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
            with open(args.report, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2)
            print(f"\nWrote conformance report: {args.report}")

        summary_md = render_summary(report)
        if args.summary:
            os.makedirs(os.path.dirname(os.path.abspath(args.summary)), exist_ok=True)
            with open(args.summary, "a", encoding="utf-8") as f:
                f.write(summary_md + "\n")
            print(f"Wrote Markdown summary: {args.summary}")
        else:
            print("\n" + summary_md)

        sys.exit(0 if overall_ok else 1)
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()


if __name__ == "__main__":
    main()
