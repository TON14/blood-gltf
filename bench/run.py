#!/usr/bin/env python3
"""Reproducible warm in-process benchmark suite for blood-gltf (schema: blood-bench-v1).

Compares blood-gltf (pure Blood, caps: [], zero FFI, zero unsafe, std.simd + std.SecureMap) against:
  - C `jkuhlmann/cgltf` (-O3 -march=x86-64-v3)
  - Pure-Rust `gltf` crate (--release AND RUSTFLAGS='-C overflow-checks=yes', when cargo/network available)
  - Blood WASM (wasm32-unknown-unknown --emit cdylib --release --opt z, 0 imports, raw/gzip size + V8 warm ms)

  - Pure-Blood warm in-process benchmark (`blood-gltf` vs C `cgltf` -O3, pure-Rust `gltf` crate, and Blood WASM V8)
Verifies identical structural digest (nodes ^ meshes<<12 ^ accessors<<24 ^ materials<<36) across every impl.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
PINNED_PATH = REPO_ROOT / "conformance" / "pinned-commits.json"
WASM_CHECK = REPO_ROOT / "conformance" / "check_wasm_imports.py"

IGNORE_PATTERNS = (
    ".git", "conformance", "bench", "testdata", ".github", ".blood", ".blood*",
    "build", "__pycache__", "*.pyc", "*.o", "*.a", "*.wasm",
    "conformance-report.json", "benchmark-report.json", "target",
)

BENCH_MODELS = [
    ("Duck.glb", "Duck/glTF-Binary/Duck.glb"),
    ("AlphaBlendModeTest.glb", "AlphaBlendModeTest/glTF-Binary/AlphaBlendModeTest.glb"),
    ("DamagedHelmet.glb", "DamagedHelmet/glTF-Binary/DamagedHelmet.glb"),
    ("BarramundiFish.glb", "BarramundiFish/glTF-Binary/BarramundiFish.glb"),
    ("ABeautifulGame.glb", "ABeautifulGame/glTF-Binary/ABeautifulGame.glb"),
    ("ABeautifulGame_draco_ktx.glb", "ABeautifulGame/glTF-Binary-KTX-ETC1S-Draco/ABeautifulGame.glb"),
    ("NodePerformanceTest.glb", "NodePerformanceTest/glTF-Binary/NodePerformanceTest.glb"),
]


def glb_json_chunk_bytes(path: Path) -> int | None:
    try:
        with path.open("rb") as f:
            hdr = f.read(20)
        if len(hdr) < 20 or hdr[:4] != b"glTF" or hdr[16:20] != b"JSON":
            return None
        import struct
        return int(struct.unpack_from("<I", hdr, 12)[0])
    except OSError:
        return None


_GNU_TIME_BIN: str | None = None
_GNU_TIME_PROBED = False


def gnu_time_bin() -> str | None:
    global _GNU_TIME_BIN, _GNU_TIME_PROBED
    if _GNU_TIME_PROBED:
        return _GNU_TIME_BIN
    _GNU_TIME_PROBED = True
    if platform.system() != "Linux":
        return None
    cand = shutil.which("time")
    if cand and Path(cand).name == "time":
        probe = subprocess.run([cand, "-f", "%M", "true"], capture_output=True, text=True)
        if probe.returncode == 0:
            _GNU_TIME_BIN = cand
    return _GNU_TIME_BIN


def run_json(cmd: list[str], cwd: Path | None = None) -> dict:
    # Prefer GNU /usr/bin/time (probed for `-f %M` support) so every native target reports
    # its true child peak RSS (KiB) rather than inheriting Python's fork() hiwater_rss.
    time_bin = gnu_time_bin()
    if time_bin:
        with tempfile.NamedTemporaryFile(prefix="blood_rss_", delete=False) as tf:
            rss_path = Path(tf.name)
        try:
            wrapped = [time_bin, "-o", str(rss_path), "-f", "%M", *cmd]
            p = subprocess.run(wrapped, cwd=cwd, capture_output=True, text=True, check=True)
            data = json.loads(p.stdout.strip().splitlines()[-1])
            rss_text = rss_path.read_text(encoding="utf-8").strip().splitlines()
            if rss_text:
                data["peak_rss_kb"] = int(rss_text[-1])
            return data
        finally:
            try:
                rss_path.unlink()
            except OSError:
                pass
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=True)
    return json.loads(p.stdout.strip().splitlines()[-1])


def ensure_cgltf(cgltf_dir: Path, pinned: dict) -> None:
    spec = pinned["upstreams"]["cgltf"]
    expected = spec["commit"]
    if (cgltf_dir / ".git").exists():
        r = subprocess.run(["git", "-C", str(cgltf_dir), "rev-parse", "HEAD"], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip() == expected and (cgltf_dir / "cgltf.h").is_file():
            return
    if cgltf_dir.exists():
        shutil.rmtree(cgltf_dir)
    cgltf_dir.mkdir(parents=True, exist_ok=True)
    for cmd in [
        ["git", "init", str(cgltf_dir)],
        ["git", "-C", str(cgltf_dir), "remote", "add", "origin", spec["url"]],
        ["git", "-C", str(cgltf_dir), "sparse-checkout", "set", "--no-cone", "/cgltf.h"],
        ["git", "-C", str(cgltf_dir), "fetch", "--depth", "1", "--filter=blob:none", "origin", expected],
        ["git", "-C", str(cgltf_dir), "checkout", "--detach", "FETCH_HEAD"],
    ]:
        subprocess.run(cmd, check=True, capture_output=True, text=True)


def ensure_sample_models(samples_dir: Path, pinned: dict) -> None:
    spec = pinned["upstreams"]["glTF-Sample-Assets"]
    expected = spec["commit"]
    sparse = [f"/Models/{rel.split('/')[0]}/{rel.split('/')[1]}/" for _, rel in BENCH_MODELS]
    if (samples_dir / ".git").exists():
        r = subprocess.run(["git", "-C", str(samples_dir), "rev-parse", "HEAD"], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip() == expected and all((samples_dir / "Models" / rel).is_file() for _, rel in BENCH_MODELS):
            return
    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    samples_dir.mkdir(parents=True, exist_ok=True)
    for cmd in [
        ["git", "init", str(samples_dir)],
        ["git", "-C", str(samples_dir), "remote", "add", "origin", spec["url"]],
        ["git", "-C", str(samples_dir), "sparse-checkout", "set", "--no-cone", *sparse],
        ["git", "-C", str(samples_dir), "fetch", "--depth", "1", "--filter=blob:none", "origin", expected],
        ["git", "-C", str(samples_dir), "checkout", "--detach", "FETCH_HEAD"],
    ]:
        subprocess.run(cmd, check=True, capture_output=True, text=True)


def build_cgltf_bench(cgltf_dir: Path, out_bin: Path) -> None:
    flags = ["-O3", "-std=c++17", f"-I{cgltf_dir}"]
    if platform.machine() in ("x86_64", "AMD64"):
        flags.append("-march=x86-64-v3")
    subprocess.run(
        ["g++", *flags, str(SCRIPT_DIR / "cgltf_bench.cpp"), "-o", str(out_bin)],
        check=True,
    )


def write_staged_workspace(ws: Path, lib_dir: Path, member_name: str) -> None:
    """Hoist root-only `toolchain:` from member `package.blood` into `workspace.blood`."""
    pkg_p = lib_dir / "package.blood"
    txt = pkg_p.read_text(encoding="utf-8")
    m = re.search(r'^\s*toolchain:\s*"([^"]+)"\s*\n', txt, re.M)
    tc_line = f'    toolchain: "{m.group(1)}"\n' if m else ""
    if m:
        pkg_p.write_text(txt[:m.start()] + txt[m.end():], encoding="utf-8")
    (ws / "workspace.blood").write_text(
        f'Workspace {{\n    members: ["{lib_dir.name}", "{member_name}"]\n{tc_line}}}\n',
        encoding="utf-8",
    )


def build_blood_bench_cli(ws: Path) -> Path:
    shutil.copytree(REPO_ROOT, ws / "gltf", ignore=shutil.ignore_patterns(*IGNORE_PATTERNS))
    shutil.copytree(SCRIPT_DIR / "blood_cli", ws / "app")
    if (REPO_ROOT / "package.lock").is_file():
        shutil.copy2(REPO_ROOT / "package.lock", ws / "package.lock")
    write_staged_workspace(ws, ws / "gltf", "app")
    subprocess.run(["blood", "pkg", "fetch"], cwd=ws, check=True)
    out_bin = ws / "gltf_bench_cli"
    subprocess.run(["blood", "build", "--release", "-o", str(out_bin)], cwd=ws / "app", check=True)
    return out_bin


def build_wasm_bench(ws: Path) -> tuple[Path, dict]:
    wasm_ws = ws / "wasm_ws"
    wasm_ws.mkdir(parents=True, exist_ok=True)
    shutil.copytree(REPO_ROOT, wasm_ws / "gltf", ignore=shutil.ignore_patterns(*IGNORE_PATTERNS))
    shutil.copytree(SCRIPT_DIR / "wasm_bench", wasm_ws / "wasm_bench")
    if (REPO_ROOT / "package.lock").is_file():
        shutil.copy2(REPO_ROOT / "package.lock", wasm_ws / "package.lock")
    write_staged_workspace(wasm_ws, wasm_ws / "gltf", "wasm_bench")
    subprocess.run(["blood", "pkg", "fetch"], cwd=wasm_ws, check=True)
    out_wasm = wasm_ws / "gltf_bench.wasm"
    subprocess.run(
        ["blood", "build", "gltf_wasm_bench", "--target", "wasm32-unknown-unknown", "--emit", "cdylib", "--release", "--opt", "z", "-o", str(out_wasm)],
        cwd=wasm_ws, check=True,
    )
    subprocess.run([sys.executable, str(WASM_CHECK), "--require-export", "wasm_parse_validate_glb", str(out_wasm)], check=True)
    raw = out_wasm.read_bytes()
    return out_wasm, {
        "wasm_raw_bytes": len(raw),
        "wasm_gzip_bytes": len(gzip.compress(raw, compresslevel=9, mtime=0)),
        "wasm_imports": 0,
    }


def try_build_rust_bench(ws: Path, overflow_checks: bool) -> Path | None:
    if not shutil.which("cargo"):
        return None
    rust_dir = ws / ("rust_ov" if overflow_checks else "rust_rel")
    shutil.copytree(SCRIPT_DIR / "rust_bench", rust_dir)
    env = os.environ.copy()
    if overflow_checks:
        env["RUSTFLAGS"] = "-C overflow-checks=yes"
    p = subprocess.run(["cargo", "build", "--release"], cwd=rust_dir, env=env, capture_output=True, text=True)
    if p.returncode != 0:
        print(f"note: skipping rust_bench (overflow_checks={overflow_checks}): {p.stderr.splitlines()[-1] if p.stderr else 'build failed'}", file=sys.stderr)
        return None
    return rust_dir / "target" / "release" / "gltf_rust_bench"


def find_model(samples_dir: Path, rel: str, name: str) -> Path | None:
    for base in (samples_dir / "Models" / rel, samples_dir / rel, REPO_ROOT / "testdata" / name):
        if base.is_file():
            return base
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--cache-dir", type=Path, default=REPO_ROOT / "conformance" / ".cache" / "upstreams")
    ap.add_argument("--cgltf-dir", type=Path, default=None)
    ap.add_argument("--samples-dir", type=Path, default=None)
    ap.add_argument("--rust", action="store_true", help="Also build and benchmark pure-Rust gltf crate (both --release and -C overflow-checks=yes)")
    ap.add_argument("--warmup", type=int, default=8)
    ap.add_argument("--iters", type=int, default=30)
    ap.add_argument("--report", type=Path, default=None)
    ap.add_argument("--summary", type=Path, default=None)
    args = ap.parse_args()

    pinned = json.loads(PINNED_PATH.read_text())
    cgltf_dir = args.cgltf_dir.resolve() if args.cgltf_dir else (args.cache_dir.resolve() / "cgltf")
    samples_dir = args.samples_dir.resolve() if args.samples_dir else (args.cache_dir.resolve() / "glTF-Sample-Assets")
    if args.fetch:
        ensure_cgltf(cgltf_dir, pinned)
        if not args.samples_dir:
            ensure_sample_models(samples_dir, pinned)
    if args.warmup < 0 or args.iters < 1:
        print("error: --warmup must be >= 0 and --iters must be >= 1", file=sys.stderr)
        return 2
    if not (cgltf_dir / "cgltf.h").is_file():
        print("error: pass --fetch or --cgltf-dir", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="blood_gltf_bench_") as td_s:
        td = Path(td_s)
        cgltf_bin = td / "cgltf_bench"
        build_cgltf_bench(cgltf_dir, cgltf_bin)
        blood_cli = build_blood_bench_cli(td / "b_ws")
        wasm_bin, wasm_info = build_wasm_bench(td)
        rust_rel = try_build_rust_bench(td, False) if args.rust else None
        rust_ov = try_build_rust_bench(td, True) if args.rust else None

        results = []
        for name, rel in BENCH_MODELS:
            p = find_model(samples_dir, rel, name)
            if p is None:
                continue
            digests = {}
            impls: list[tuple[str, list[str]]] = [
                ("cgltf_o3", [str(cgltf_bin), str(p), str(args.warmup), str(args.iters)]),
                ("blood_release", [str(blood_cli), str(p), str(args.warmup), str(args.iters)]),
            ]
            if rust_rel:
                impls.append(("rust_gltf_rel", [str(rust_rel), str(p), str(args.warmup), str(args.iters)]))
            if rust_ov:
                impls.append(("rust_gltf_checked", [str(rust_ov), str(p), str(args.warmup), str(args.iters)]))
            if shutil.which("node"):
                impls.append(("blood_wasm_v8", ["node", str(SCRIPT_DIR / "wasm_bench.mjs"), str(wasm_bin), str(p), str(max(2, args.warmup // 2)), str(max(5, args.iters // 2))]))

            for impl_name, cmd in impls:
                try:
                    r = run_json(cmd)
                except subprocess.CalledProcessError as e:
                    # Only external rust_gltf rival is permitted to fail on unsupported extensions (e.g., Draco/KTX2).
                    if impl_name.startswith("rust_gltf_"):
                        print(f"note: {impl_name} unsupported/failed on {name}: rc={e.returncode}", file=sys.stderr)
                        continue
                    raise
                d_str = str(r["digest"])
                digests[impl_name] = d_str
                jbytes = glb_json_chunk_bytes(p)
                med_ms = float(r["median_ms"])
                json_mb_s = round((jbytes / (1024.0 * 1024.0)) / (med_ms / 1000.0), 2) if (jbytes and med_ms > 0) else None
                results.append({
                    "case": name,
                    "impl": impl_name,
                    "median_ms": round(med_ms, 4),
                    "p95_ms": round(r["p95_ms"], 4),
                    "throughput_mb_s": round(r["throughput_mb_s"], 2),
                    "json_bytes": jbytes,
                    "json_mb_s": json_mb_s,
                    "peak_rss_kb": r.get("peak_rss_kb"),
                    "in_bytes": r["in_bytes"],
                    "digest": d_str,
                })
            if len(set(digests.values())) > 1:
                raise RuntimeError(f"Digest mismatch on {name}: {digests}")
        if not results:
            raise RuntimeError("0 benchmark models found; pass --fetch or --samples-dir")

        report = {
            "schema": "blood-bench-v1",
            "repo": "TON14/blood-gltf",
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "host": {"platform": platform.platform(), "machine": platform.machine(), "cpus": os.cpu_count()},
            "wasm": wasm_info,
            "results": results,
        }
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, indent=2) + "\n")

        lines = [
            "### blood-gltf Warm In-Process Parse + Validate Benchmark (`blood-bench-v1`)",
            "",
            "| Model | Impl | Median (ms) | p95 (ms) | JSON (MB/s) | Total GLB (MB/s, view) | Peak RSS (KiB) | Digest |",
            "|---|---|---:|---:|---:|---:|---:|---|",
        ]
        for row in results:
            rss = row["peak_rss_kb"] if row["peak_rss_kb"] is not None else "—"
            jmbs = f"{row['json_mb_s']:.1f}" if row["json_mb_s"] is not None else "—"
            lines.append(f"| `{row['case']}` | `{row['impl']}` | {row['median_ms']:.3f} | {row['p95_ms']:.3f} | {jmbs} | {row['throughput_mb_s']:.1f} | {rss} | `{row['digest']}` |")
        lines.append("")
        lines.append(f"WASM zero-import cdylib: `{wasm_info['wasm_raw_bytes']}` B raw / `{wasm_info['wasm_gzip_bytes']}` B gzip-9 / `{wasm_info['wasm_imports']}` imports.")
        md = "\n".join(lines) + "\n"
        print(md)
        if args.summary:
            args.summary.parent.mkdir(parents=True, exist_ok=True)
            args.summary.write_text(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
