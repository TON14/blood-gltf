#!/usr/bin/env python3
"""Practical end-to-end benchmark suite for blood-gltf.

Measures real-world workloads in one release binary plus incremental `blood check` speed:
  - parse_validate (zero-copy view, drop inside timer)
  - accessor_vec3_extract (scalar vs std.simd.f32x4)
  - mesh_bounds_zero_alloc (std.simd.f32x4, 0 heap allocs)
  - world_matrices (NodePerformanceTest.glb, 10,002 nodes)
  - draco_decode_e2e (all Khronos Draco models in --samples-dir: seq vs PoolTasks par)
  - roundtrip_encode_glb (encode_document_glb + parse_glb_document_view)
  - incremental_blood_check (warm check -> 1-line comment/body edit -> timed check)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent

IGNORE_PATTERNS = (
    ".git", "conformance", "bench", "testdata", "examples", ".github",
    ".blood", ".blood*", "build", "__pycache__", "*.pyc", "*.o", "*.a",
    "*.wasm", "conformance-report.json", "benchmark-report.json", "target",
)

PROBE_BLOOD = r'''namespace gltf

fn sort_u64(mut xs: Vec<u64>) {
    xs.sort()
}

fn median_ms(mut xs: Vec<u64>) -> f64 {
    sort_u64(mut xs)
    xs[xs.len() / 2].to_f64() / 1000000.0
}

fn fill_vec3_f32_scalar(buf: [u8], base: u64, count: u64, mut out: Vec<[f32; 3]>) {
    for i in 0..count {
        let at = base + i * 12
        out[i] = [read_f32_le(buf, at), read_f32_le(buf, at + 4), read_f32_le(buf, at + 8)]
    }
}

pub fn bench_parse_validate_view(bytes: [u8], warmup: u64, iters: u64) -> (f64, u64) fails { Error } {
    let limits = Limits.default()
    let dig: u64 = 0
    for _ in 0..warmup {
        let (doc, _bin) = parse_glb_document_view(bytes, limits)?
        dig = doc.nodes.len() ^ (doc.meshes.len() << 12) ^ (doc.accessors.len() << 24)
        let _ = dig.black_box()
    }
    let ts: Vec<u64> = Vec.with_capacity<u64>(iters)
    for _ in 0..iters {
        let t0 = std.perf.now_ns()
        let (doc, _bin) = parse_glb_document_view(bytes, limits)?
        dig = doc.nodes.len() ^ (doc.meshes.len() << 12) ^ (doc.accessors.len() << 24)
        let _ = dig.black_box()
        let t1 = std.perf.now_ns()
        ts.push(t1 - t0)
    }
    (median_ms(mut ts), dig)
}

pub fn bench_vec3_and_bounds(verts: u64, warmup: u64, iters: u64) -> (f64, f64, f64, u64) fails { Error } {
    let wb = std.bytes.Writer.with_capacity(verts * 12)
    for i in 0..verts {
        let fi = i.to_f32() * 0.01f32
        wb.push_u32_le(std.f32.to_bits(fi - 10.0f32))
        wb.push_u32_le(std.f32.to_bits(fi * 0.5f32))
        wb.push_u32_le(std.f32.to_bits(-fi + 3.0f32))
    }
    let buf = wb.into_vec()
    let out_s = Vec.filled<[f32; 3]>(verts, [0.0, 0.0, 0.0])
    let out_v = Vec.filled<[f32; 3]>(verts, [0.0, 0.0, 0.0])
    let chk: u64 = 0

    for _ in 0..warmup {
        fill_vec3_f32_scalar(buf.view_of(), 0, verts, mut out_s)
        fill_vec3_f32_tight(buf.view_of(), 0, verts, mut out_v)
        let _ = mesh_bounds_vec3_f32_simd(buf.view_of(), 0, verts, 0)?
    }
    let ts_s: Vec<u64> = Vec.with_capacity<u64>(iters)
    let ts_v: Vec<u64> = Vec.with_capacity<u64>(iters)
    let ts_b: Vec<u64> = Vec.with_capacity<u64>(iters)
    for _ in 0..iters {
        let t0 = std.perf.now_ns()
        fill_vec3_f32_scalar(buf.view_of(), 0, verts, mut out_s)
        let _ = out_s[verts - 1][0].black_box()
        let t1 = std.perf.now_ns()
        fill_vec3_f32_tight(buf.view_of(), 0, verts, mut out_v)
        let _ = out_v[verts - 1][0].black_box()
        let t2 = std.perf.now_ns()
        let mb = mesh_bounds_vec3_f32_simd(buf.view_of(), 0, verts, 0)?
        if mb is .Some((lo, hi)) {
            chk = (lo[0] + hi[2]).to_i64().to_u64()
        }
        let _ = chk.black_box()
        let t3 = std.perf.now_ns()
        ts_s.push(t1 - t0)
        ts_v.push(t2 - t1)
        ts_b.push(t3 - t2)
    }
    for i in 0..verts {
        if out_s[i] != out_v[i] {
            fail Error.new(.InvalidValue, "SIMD vec3 output diverged from scalar", i)
        }
    }
    (median_ms(mut ts_s), median_ms(mut ts_v), median_ms(mut ts_b), chk)
}

pub fn bench_world_matrices(bytes: [u8], warmup: u64, iters: u64) -> (f64, u64) fails { Error } {
    let limits = Limits.default()
    let (doc, _bin) = parse_glb_document_view(bytes, limits)?
    for _ in 0..warmup {
        let wm = world_matrices(doc)?
        let _ = wm.len().black_box()
    }
    let ts: Vec<u64> = Vec.with_capacity<u64>(iters)
    for _ in 0..iters {
        let t0 = std.perf.now_ns()
        let wm = world_matrices(doc)?
        let _ = wm[wm.len() - 1][12].black_box()
        let t1 = std.perf.now_ns()
        ts.push(t1 - t0)
    }
    (median_ms(mut ts), doc.nodes.len())
}

pub fn bench_roundtrip_glb(bytes: [u8], warmup: u64, iters: u64) -> (f64, u64) fails { Error } {
    let limits = Limits.default()
    let (doc, bin_view) = parse_glb_document_view(bytes, limits)?
    let out_len: u64 = 0
    for _ in 0..warmup {
        let enc = encode_document_glb(doc, bin_view, limits)?
        let (d2, _b2) = parse_glb_document_view(enc.view_of(), limits)?
        out_len = enc.len() ^ d2.nodes.len()
        let _ = out_len.black_box()
    }
    let ts: Vec<u64> = Vec.with_capacity<u64>(iters)
    for _ in 0..iters {
        let t0 = std.perf.now_ns()
        let enc = encode_document_glb(doc, bin_view, limits)?
        let (d2, _b2) = parse_glb_document_view(enc.view_of(), limits)?
        out_len = enc.len() ^ d2.nodes.len()
        let _ = out_len.black_box()
        let t1 = std.perf.now_ns()
        ts.push(t1 - t0)
    }
    (median_ms(mut ts), out_len)
}

pub fn bench_draco_seq_vs_par(bytes: [u8], is_glb: bool, iters: u64) -> (f64, f64, u64) needs { ResourceLoader, std.tasks.Tasks } fails { Error } {
    let limits = Limits.default()
    // Warmup both sequential and parallel Draco decode paths before timing.
    if is_glb {
        let (ws, wbs) = parse_glb_document_view(bytes, limits)?
        let _ = resolve_all_buffers_and_draco_with(move ws, wbs, limits)?
        let (wp, wbp) = parse_glb_document_view(bytes, limits)?
        let _ = resolve_all_buffers_and_draco_with_par(move wp, wbp, limits)?
    } else {
        let ws = parse(bytes, limits)?
        let _ = resolve_all_buffers_and_draco_with(move ws, [], limits)?
        let wp = parse(bytes, limits)?
        let _ = resolve_all_buffers_and_draco_with_par(move wp, [], limits)?
    }
    let ts_seq: Vec<u64> = Vec.with_capacity<u64>(iters)
    let ts_par: Vec<u64> = Vec.with_capacity<u64>(iters)
    let total_bytes: u64 = 0
    for _ in 0..iters {
        let t0 = std.perf.now_ns()
        let bufs_s = if is_glb {
            let (doc_s, bin_s) = parse_glb_document_view(bytes, limits)?
            let (_ds, b) = resolve_all_buffers_and_draco_with(move doc_s, bin_s, limits)?
            b
        } else {
            let doc_s = parse(bytes, limits)?
            let (_ds, b) = resolve_all_buffers_and_draco_with(move doc_s, [], limits)?
            b
        }
        let s_sum: u64 = 0
        for bi in 0..bufs_s.len() { s_sum += bufs_s[bi].len() }
        let _ = s_sum.black_box()
        let t1 = std.perf.now_ns()
        ts_seq.push(t1 - t0)

        let t2 = std.perf.now_ns()
        let bufs_p = if is_glb {
            let (doc_p, bin_p) = parse_glb_document_view(bytes, limits)?
            let (_dp, b) = resolve_all_buffers_and_draco_with_par(move doc_p, bin_p, limits)?
            b
        } else {
            let doc_p = parse(bytes, limits)?
            let (_dp, b) = resolve_all_buffers_and_draco_with_par(move doc_p, [], limits)?
            b
        }
        let p_sum: u64 = 0
        for bi in 0..bufs_p.len() { p_sum += bufs_p[bi].len() }
        let _ = p_sum.black_box()
        let t3 = std.perf.now_ns()
        ts_par.push(t3 - t2)

        if s_sum != p_sum || bufs_s.len() != bufs_p.len() {
            fail Error.new(.InvalidValue, "Draco parallel buffer count/size mismatch vs sequential", s_sum)
        }
        for bi in 0..bufs_s.len() {
            if bufs_s[bi].view_of() != bufs_p[bi].view_of() {
                fail Error.new(.InvalidValue, "Draco parallel decoded bytes differ from sequential", bi)
            }
        }
        total_bytes = s_sum
    }
    (median_ms(mut ts_seq), median_ms(mut ts_par), total_bytes)
}
'''

APP_MAIN = r'''namespace practical_app

layer DirLoader(base: str): gltf.ResourceLoader needs { std.sys.Fs } {
    fn load(uri: str) -> Vec<u8> fails { gltf.Error } {
        let full = std.path.join(base, uri)
        std.sys.Fs.read(full) catch {
            std.sys.IoError { .. } => fail gltf.Error.new(.ResourceNotFound, "failed to read $full", 0),
        }
    }
}

pub fn main() -> u8 fails { std.sys.IoError, gltf.Error, std.Malformed, std.Overflow } {
    provide { std.sys.Host } {
        let args = std.os.args()
        if args.len() < 2 {
            std.sys.Stdio.eprintln("usage: practical_app <node_perf.glb> <roundtrip.glb> [draco.glb|draco.gltf ...]")
            return 2
        }
        let node_bytes = std.sys.Fs.read(args[0])?
        let rt_bytes = std.sys.Fs.read(args[1])?
        let (pv_ms, pv_dig) = gltf.bench_parse_validate_view(node_bytes.view_of(), 3, 15)?
        let (v3_s, v3_v, mb_ms, v3_chk) = gltf.bench_vec3_and_bounds(262144, 5, 20)?
        let (wm_ms, wm_n) = gltf.bench_world_matrices(node_bytes.view_of(), 3, 15)?
        let (rt_ms, rt_chk) = gltf.bench_roundtrip_glb(rt_bytes.view_of(), 3, 15)?

        let draco_seq_sum: f64 = 0.0
        let draco_par_sum: f64 = 0.0
        let draco_count: u64 = 0
        let draco_bytes: u64 = 0
        for i in 2..args.len() {
            let path = args[i]
            let is_glb = path.ends_with(".glb") || path.ends_with(".GLB")
            let base = std.path.parent(path) catch { std.NotFound { .. } => "." }
            let db = std.sys.Fs.read(path)?
            let (sq, pa, nb) = provide { DirLoader(base), std.tasks.PoolTasks } {
                gltf.bench_draco_seq_vs_par(db.view_of(), is_glb, 3)?
            }
            draco_seq_sum += sq
            draco_par_sum += pa
            draco_bytes += nb
            draco_count += 1
        }
        std.sys.Stdio.write_out("{\"parse_validate_ms\":$pv_ms,\"parse_validate_digest\":$pv_dig,\"vec3_verts\":262144,\"vec3_scalar_ms\":$v3_s,\"vec3_simd_ms\":$v3_v,\"mesh_bounds_simd_ms\":$mb_ms,\"vec3_chk\":$v3_chk,\"world_matrices_ms\":$wm_ms,\"world_matrices_nodes\":$wm_n,\"roundtrip_glb_ms\":$rt_ms,\"roundtrip_chk\":$rt_chk,\"draco_models\":$draco_count,\"draco_seq_total_ms\":$draco_seq_sum,\"draco_par_total_ms\":$draco_par_sum,\"draco_decoded_bytes\":$draco_bytes}\n")?
        0
    }
}
'''


def find_draco_models(samples_dir: Path) -> list[Path]:
    found: list[Path] = []
    root = samples_dir / "Models" if (samples_dir / "Models").is_dir() else samples_dir
    for p in sorted(root.rglob("*.glb")):
        try:
            with p.open("rb") as f:
                hdr = f.read(20)
            if len(hdr) < 20 or hdr[:4] != b"glTF" or hdr[16:20] != b"JSON":
                continue
            import struct
            jlen = struct.unpack_from("<I", hdr, 12)[0]
            if jlen > 32 * 1024 * 1024:
                continue
            with p.open("rb") as f:
                f.seek(20)
                if b"KHR_draco_mesh_compression" in f.read(jlen):
                    found.append(p)
        except OSError:
            continue
    for p in sorted(root.rglob("*.gltf")):
        try:
            if p.stat().st_size > 32 * 1024 * 1024:
                continue
            if b"KHR_draco_mesh_compression" in p.read_bytes():
                found.append(p)
        except OSError:
            continue
    return found


def measure_incremental_check(repo_root: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="blood_gltf_inccheck_") as td_s:
        td = Path(td_s)
        work = td / "gltf"
        shutil.copytree(repo_root, work, ignore=shutil.ignore_patterns(*IGNORE_PATTERNS))
        subprocess.run(["blood", "pkg", "fetch"], cwd=work, check=True, capture_output=True)
        # Cold/warm check populates incremental cache.
        t0 = time.perf_counter()
        subprocess.run(["blood", "check"], cwd=work, check=True, capture_output=True)
        warm_ms = (time.perf_counter() - t0) * 1000.0

        # 1-line comment edit (no semantic change).
        target = work / "scene.blood"
        orig = target.read_text(encoding="utf-8")
        comment_ms_list = []
        for i in range(3):
            target.write_text(orig + f"\n// incremental-check comment {i}\n", encoding="utf-8")
            tc0 = time.perf_counter()
            subprocess.run(["blood", "check"], cwd=work, check=True, capture_output=True)
            comment_ms_list.append((time.perf_counter() - tc0) * 1000.0)

        # 1-line body edit inside a function.
        body_ms_list = []
        for i in range(3):
            edited = orig.replace("let sx = s[0]", f"let sx = s[0] + {(i + 1) * 0.0:.1f}", 1)
            assert edited != orig
            target.write_text(edited, encoding="utf-8")
            tb0 = time.perf_counter()
            subprocess.run(["blood", "check"], cwd=work, check=True, capture_output=True)
            body_ms_list.append((time.perf_counter() - tb0) * 1000.0)

        return {
            "cold_check_ms": round(warm_ms, 2),
            "comment_edit_median_ms": round(statistics.median(comment_ms_list), 2),
            "body_edit_median_ms": round(statistics.median(body_ms_list), 2),
        }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples-dir", type=Path, default=REPO_ROOT / "conformance" / ".cache" / "upstreams" / "glTF-Sample-Assets")
    ap.add_argument("--report", type=Path, default=None)
    args = ap.parse_args()

    models_root = args.samples_dir / "Models" if (args.samples_dir / "Models").is_dir() else args.samples_dir
    node_perf = models_root / "NodePerformanceTest" / "glTF-Binary" / "NodePerformanceTest.glb"
    rt_model = models_root / "DamagedHelmet" / "glTF-Binary" / "DamagedHelmet.glb"
    if not rt_model.is_file():
        rt_model = REPO_ROOT / "testdata" / "Duck.glb"
    if not node_perf.is_file():
        node_perf = REPO_ROOT / "testdata" / "RiggedSimple.glb"

    draco_models = find_draco_models(args.samples_dir)
    if not draco_models:
        raise RuntimeError(f"0 Draco models found under {args.samples_dir}")

    with tempfile.TemporaryDirectory(prefix="blood_gltf_practical_") as td_s:
        td = Path(td_s)
        shutil.copytree(REPO_ROOT, td / "gltf", ignore=shutil.ignore_patterns(*IGNORE_PATTERNS))
        (td / "gltf" / "practical_probe.blood").write_text(PROBE_BLOOD, encoding="utf-8")
        app = td / "app"
        app.mkdir()
        (app / "package.blood").write_text(
            'Package { name: "practical_app", entry: "practical_app.main", deps: [Dep { name: "gltf" }], caps: [.Fs, .Env, .Stdio, .Scheduler] }\n',
            encoding="utf-8",
        )
        (app / "main.blood").write_text(APP_MAIN, encoding="utf-8")
        if (REPO_ROOT / "package.lock").is_file():
            shutil.copy2(REPO_ROOT / "package.lock", td / "package.lock")
        pkg_p = td / "gltf" / "package.blood"
        pkg_txt = pkg_p.read_text(encoding="utf-8")
        m = re.search(r'^\s*toolchain:\s*"([^"]+)"\s*\n', pkg_txt, re.M)
        tc_line = f'    toolchain: "{m.group(1)}"\n' if m else ""
        if m:
            pkg_p.write_text(pkg_txt[:m.start()] + pkg_txt[m.end():], encoding="utf-8")
        (td / "workspace.blood").write_text(f'Workspace {{\n    members: ["gltf", "app"]\n{tc_line}}}\n', encoding="utf-8")
        subprocess.run(["blood", "pkg", "fetch"], cwd=td, check=True, capture_output=True)
        out_bin = td / "practical_app"
        subprocess.run(["blood", "build", "--release", "-o", str(out_bin)], cwd=app, check=True)

        cmd = [str(out_bin), str(node_perf), str(rt_model), *[str(p) for p in draco_models]]
        p = subprocess.run(cmd, capture_output=True, text=True, check=True)
        data = json.loads(p.stdout.strip().splitlines()[-1])

    inc = measure_incremental_check(REPO_ROOT)
    data["incremental_check"] = inc
    data["node_perf_model"] = node_perf.name
    data["roundtrip_model"] = rt_model.name
    data["draco_files"] = [str(p.relative_to(models_root)) for p in draco_models]

    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    speedup_v3 = data["vec3_scalar_ms"] / data["vec3_simd_ms"] if data["vec3_simd_ms"] > 0 else 0.0
    speedup_dr = data["draco_seq_total_ms"] / data["draco_par_total_ms"] if data["draco_par_total_ms"] > 0 else 0.0
    print("### blood-gltf Practical End-to-End Benchmarks")
    print("")
    print("| Benchmark | Result |")
    print("|---|---|")
    print(f"| `parse_validate` (`{node_perf.name}`, zero-copy view + drop) | {data['parse_validate_ms']:.3f} ms (digest `{data['parse_validate_digest']}`) |")
    print(f"| `accessor_vec3_extract` (262,144 verts: scalar vs `f32x4`) | {data['vec3_scalar_ms']:.3f} ms -> {data['vec3_simd_ms']:.3f} ms ({speedup_v3:.2f}x) |")
    print(f"| `mesh_bounds_zero_alloc` (262,144 verts, `f32x4`, 0 allocs) | {data['mesh_bounds_simd_ms']:.3f} ms |")
    print(f"| `world_matrices` ({data['world_matrices_nodes']} nodes) | {data['world_matrices_ms']:.3f} ms |")
    print(f"| `roundtrip_encode_glb` (`{rt_model.name}`) | {data['roundtrip_glb_ms']:.3f} ms |")
    print(f"| `draco_decode_e2e` ({data['draco_models']} models: seq vs `PoolTasks` par) | {data['draco_seq_total_ms']:.2f} ms -> {data['draco_par_total_ms']:.2f} ms ({speedup_dr:.2f}x, {data['draco_decoded_bytes']} B) |")
    print(f"| `incremental_blood_check` (cold / comment edit / body edit) | {inc['cold_check_ms']:.1f} / {inc['comment_edit_median_ms']:.1f} / {inc['body_edit_median_ms']:.1f} ms |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
