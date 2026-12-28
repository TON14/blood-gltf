#!/usr/bin/env python3
"""Grammar-aware structural fuzzer and hostile resource bomb suite against release gltf_oracle_cli."""
import argparse
import copy
import json
import multiprocessing as mp
import os
import random
import struct
import subprocess
import sys
import tempfile
import time

VALID_RCS = {0, 1, 3}

SAMPLE_SEED_RELS = [
    "Duck/glTF-Binary/Duck.glb",
    "BoxTextured/glTF-Binary/BoxTextured.glb",
    "SimpleSparseAccessor/glTF-Embedded/SimpleSparseAccessor.gltf",
    "InterpolationTest/glTF-Binary/InterpolationTest.glb",
    "AnimatedColorsCube/glTF-Binary/AnimatedColorsCube.glb",
    "SheenChair/glTF-Binary/SheenChair.glb",
]
SYNTH_SEED_RELS = [
    "mat2_i8_tight_sparse.glb",
    "anim_cubic_step_linear.glb",
]


def pad4(b: bytes, fill: bytes = b"\x00") -> bytes:
    r = len(b) % 4
    return b if r == 0 else b + fill * (4 - r)


def pack_glb(doc_bytes: bytes, bin_bytes: bytes | None, extra=None) -> bytes:
    js = pad4(doc_bytes, b" ")
    chunks = [(0x4E4F534A, js)]
    if bin_bytes is not None:
        chunks.append((0x004E4942, pad4(bin_bytes, b"\x00")))
    if extra:
        for ct, cd in extra:
            chunks.append((ct, cd))
    total = 12 + sum(8 + len(d) for _, d in chunks)
    out = bytearray(struct.pack("<III", 0x46546C67, 2, total))
    for ct, cd in chunks:
        out += struct.pack("<II", len(cd), ct)
        out += cd
    return bytes(out)


def split_glb(raw: bytes):
    _magic, _ver, _total = struct.unpack_from("<III", raw, 0)
    jlen, _jtype = struct.unpack_from("<II", raw, 12)
    doc = json.loads(raw[20 : 20 + jlen].decode("utf-8"))
    off = 20 + jlen
    bn = b""
    if off + 8 <= len(raw):
        blen, _btype = struct.unpack_from("<II", raw, off)
        bn = raw[off + 8 : off + 8 + blen]
    return doc, bn


def mutate_json_obj(rng, obj):
    op = rng.randrange(12)
    if op == 0 and isinstance(obj, dict) and obj:
        k = rng.choice(list(obj.keys()))
        obj[k] = rng.choice([None, True, False, 0, -1, 1.5, 2**64 - 1, "", [], {}, "NaN", "\x00bad"])
    elif op == 1 and isinstance(obj, dict):
        obj[rng.choice(["byteOffset", "byteStride", "count", "bufferView", "buffer", "node", "material"])] = rng.choice([-1, 0, 1, 3, 4, 255, 256, 2**32, 2**63])
    elif op == 2 and isinstance(obj, dict):
        obj["extras"] = rng.choice([{"a": {"a": 1}}, [1, 2, 3], "hi\u0000", 1e308, None, {"k": "v" * 200}])
    elif op == 3 and isinstance(obj, dict):
        obj["extensions"] = rng.choice([[], 123, {"KHR_unknown": {"x": [1, 2]}}, {"KHR_lights_punctual": {"lights": []}}, {"KHR_node_visibility": {"visible": "nope"}}, {"KHR_texture_transform": {"offset": [1, 2, 3], "rotation": 1e300}}])
    elif op == 4 and isinstance(obj, dict) and isinstance(obj.get("accessors"), list) and obj["accessors"]:
        acc = rng.choice(obj["accessors"])
        if isinstance(acc, dict):
            sub = rng.randrange(5)
            if sub == 0:
                acc["min"] = rng.choice([[], [0], [1e38, -1e38, 0], [5, 0, 0]])
            elif sub == 1:
                acc["max"] = rng.choice([[], [0], [-5, 0, 0]])
            elif sub == 2:
                acc["sparse"] = {"count": rng.choice([0, 1, 999999, 2**62]), "indices": {"bufferView": rng.choice([0, 99]), "componentType": rng.choice([5121, 5123, 5125, 5126])}, "values": {"bufferView": rng.choice([0, 99])}}
            elif sub == 3:
                acc["normalized"] = rng.choice([True, False, 1])
            elif sub == 4:
                acc["type"] = rng.choice(["SCALAR", "MAT2", "MAT3", "MAT4", "BAD"])
    elif op == 5 and isinstance(obj, dict) and isinstance(obj.get("bufferViews"), list) and obj["bufferViews"]:
        bv = rng.choice(obj["bufferViews"])
        if isinstance(bv, dict):
            bv["byteStride"] = rng.choice([0, 1, 3, 4, 8, 252, 256, 2**62])
            bv["byteOffset"] = rng.choice([-4, 0, 1, 2, 3, 2**62])
            bv["target"] = rng.choice([0, 34962, 34963, 99999])
    elif op == 6 and isinstance(obj, dict) and isinstance(obj.get("buffers"), list) and obj["buffers"]:
        bf = rng.choice(obj["buffers"])
        if isinstance(bf, dict):
            bf["uri"] = rng.choice([
                "data:;base64,AA==", "data:application/octet-stream;base64,***",
                "data:text/plain,abc", "data:application/gltf-buffer;base64,",
                "../secret.bin", "%252e%252e/x.bin", "./../x.bin", "http://evil/x.bin",
                "foo\\bar.bin", "a//b.bin", "./", ".", "x.bin ", "x.bin.", "x\x00.bin",
                "valid.bin#frag", "valid.bin?q=1",
            ])
    elif op == 7 and isinstance(obj, dict) and isinstance(obj.get("nodes"), list) and obj["nodes"]:
        nd = rng.choice(obj["nodes"])
        if isinstance(nd, dict):
            ch = rng.randrange(4)
            if ch == 0:
                nd["children"] = [0]
            elif ch == 1:
                nd["matrix"] = [1] * rng.choice([15, 16, 17])
            elif ch == 2:
                nd["rotation"] = [0, 0, 0, 0]
            elif ch == 3:
                nd["weights"] = [1.0, 2.0]
    elif op == 8 and isinstance(obj, dict) and isinstance(obj.get("animations"), list) and obj["animations"]:
        an = rng.choice(obj["animations"])
        if isinstance(an, dict) and isinstance(an.get("channels"), list) and an["channels"]:
            c = rng.choice(an["channels"])
            if isinstance(c, dict) and isinstance(c.get("target"), dict):
                c["target"]["path"] = rng.choice(["translation", "pointer", "weights", "bad"])
                c["target"]["extensions"] = {"KHR_animation_pointer": {"pointer": rng.choice(["", "noprefix", "/~2bad", "/materials/0/pbrMetallicRoughness/baseColorFactor"])}}
    elif op == 9 and isinstance(obj, dict) and isinstance(obj.get("meshes"), list) and obj["meshes"]:
        ms = rng.choice(obj["meshes"])
        if isinstance(ms, dict) and isinstance(ms.get("primitives"), list) and ms["primitives"]:
            p = rng.choice(ms["primitives"])
            if isinstance(p, dict) and isinstance(p.get("attributes"), dict):
                p["attributes"][rng.choice(["TEXCOORD_00", "UNKNOWN", "_OK", "", "JOINTS_0"])] = rng.choice([0, 99])
    elif op == 10 and isinstance(obj, dict):
        nested = [v for v in obj.values() if isinstance(v, (dict, list)) and v]
        if nested:
            tgt = rng.choice(nested)
            if isinstance(tgt, list) and tgt and isinstance(tgt[0], dict):
                mutate_json_obj(rng, rng.choice(tgt))
            elif isinstance(tgt, dict):
                mutate_json_obj(rng, tgt)
    elif op == 11 and isinstance(obj, dict):
        if obj:
            del obj[rng.choice(list(obj.keys()))]
    return obj


def generate_case(rng, loaded_seeds):
    is_glb, base_doc, base_bin, base_raw = rng.choice(loaded_seeds)
    mode = rng.randrange(10)
    if mode < 6:
        doc = copy.deepcopy(base_doc)
        for _ in range(rng.randint(1, 3)):
            mutate_json_obj(rng, doc)
        jb = json.dumps(doc).encode("utf-8", "replace")
        if rng.random() < 0.15 and jb.startswith(b"{"):
            jb = b'{"asset":{"version":"2.0"},' + jb[1:]
        if rng.random() < 0.08:
            jb = jb.replace(b"1.0", b"1e309", 1)
        if is_glb:
            bb = bytearray(base_bin)
            if bb and rng.random() < 0.3:
                for _ in range(rng.randint(1, 4)):
                    bb[rng.randrange(len(bb))] = rng.randrange(256)
            extra = None
            if rng.random() < 0.15:
                extra = [(rng.choice([0x54584554, 0x4E4F534A, 0x004E4942]), b"ABCD" * rng.randint(0, 3) + rng.choice([b"", b"X"]))]
            return ".glb", pack_glb(jb, bytes(bb), extra)
        return ".gltf", jb
    elif mode < 8:
        raw = bytearray(base_raw)
        if raw:
            sub = rng.randrange(3)
            if sub == 0:
                cut = rng.randrange(len(raw))
                raw = raw[:cut]
            elif sub == 1:
                for _ in range(rng.randint(1, 8)):
                    raw[rng.randrange(len(raw))] ^= rng.randint(1, 255)
            else:
                raw += b"\x00" * rng.randint(1, 7)
        return ".glb" if is_glb else ".gltf", bytes(raw)
    else:
        raw = rng.choice([
            b'{"asset":{"version":"2.0"},"accessors":[{"type":"VEC3","componentType":5126,"count":1,"min":[0,0,0],"max":[0,0,0],"byteOffset":0}]}',
            b'{"asset":{"version":"2.0"},"nodes":[{}],"animations":[{"samplers":[{"input":0,"output":0}],"channels":[{"sampler":0,"target":{"node":0,"path":"scale"}}]}]}',
            b'{"asset":{"version":"02.0"}}',
            b'{"asset":{"version":"2.0"}}' + b"\x00",
            b'{"extras":' + b'[' * rng.randint(1, 70) + b'0' + b']' * rng.randint(1, 70) + b'}',
        ])
        return ".gltf", raw


_SEEDS_LOADED = None
_BLOOD_CLI = None


def _init_worker(seeds, blood_cli: str):
    global _SEEDS_LOADED, _BLOOD_CLI
    _SEEDS_LOADED = seeds
    _BLOOD_CLI = blood_cli


def _run_batch(args):
    worker_id, count, seed_base = args
    rng = random.Random(seed_base + worker_id * 1000003)
    crashes = []
    ok_cnt = 0
    err_cnt = 0
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(count):
            ext, data = generate_case(rng, _SEEDS_LOADED)
            p = os.path.join(tmp, f"f{ext}")
            with open(p, "wb") as f:
                f.write(data)
            try:
                r = subprocess.run([_BLOOD_CLI, p], capture_output=True, timeout=2.0)
            except subprocess.TimeoutExpired:
                crashes.append(("TIMEOUT", worker_id, i, ext, data[:200000]))
                continue
            if r.returncode not in VALID_RCS:
                crashes.append((f"RC={r.returncode}", worker_id, i, ext, data[:200000]))
            elif r.returncode == 0:
                ok_cnt += 1
            else:
                err_cnt += 1
    return ok_cnt, err_cnt, crashes


def run_bombs(blood_cli: str):
    print("\n=== Hostile Resource Bombs ===")
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        bombs = []
        b1 = b'{"asset":{"version":"2.0"},"nodes":[' + b",".join([b"{}"] * 100001) + b"]}"
        bombs.append(("100001_nodes", ".gltf", b1, False, "LimitExceeded"))
        b2 = b'{"asset":{"version":"2.0"},"extras":' + b'{"a":' * 65 + b"1" + b"}" * 65 + b"}"
        bombs.append(("65_nested_json", ".gltf", b2, False, "LimitExceeded"))
        n = 5000
        nodes = [{"children": [i + 1]} for i in range(n - 1)] + [{}]
        doc3 = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": nodes, "skins": [{"joints": list(range(n))}]}
        bombs.append(("skin_chain_5000", ".gltf", json.dumps(doc3).encode(), True, None))
        zbuf = os.path.join(tmp, "z40m.bin")
        with open(zbuf, "wb") as f:
            f.seek(40 * 1024 * 1024 - 1)
            f.write(b"\x00")
        doc4 = {"asset": {"version": "2.0"}, "buffers": [{"uri": "z40m.bin", "byteLength": 40 * 1024 * 1024} for _ in range(10)]}
        bombs.append(("cumul_400mb_buffers", ".gltf", json.dumps(doc4).encode(), False, "LimitExceeded"))
        doc5 = {
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": 16}],
            "bufferViews": [{"buffer": 0, "byteLength": 16}],
            "accessors": [{"bufferView": 0, "componentType": 5126, "count": 2**60, "type": "VEC3",
                           "sparse": {"count": 2**60, "indices": {"bufferView": 0, "componentType": 5125}, "values": {"bufferView": 0}}}],
        }
        bombs.append(("huge_count_2p60", ".gltf", json.dumps(doc5).encode(), False, "BufferOverflow"))
        b6 = b'{"asset":{"version":"2.0"},"buffers":[{"byteLength":10,"uri":"data:application/octet-stream;base64,' + b"!" * (1024 * 1024) + b'"}]}'
        bombs.append(("1mb_bad_base64_uri", ".gltf", b6, False, "InvalidBase64"))
        chunks = b"".join(struct.pack("<II", 0, 0x54584554) for _ in range(100001))
        js7 = pad4(b'{"asset":{"version":"2.0"}}', b" ")
        total7 = 12 + 8 + len(js7) + len(chunks)
        b7 = struct.pack("<III", 0x46546C67, 2, total7) + struct.pack("<II", len(js7), 0x4E4F534A) + js7 + chunks
        bombs.append(("100001_glb_chunks", ".glb", b7, False, "LimitExceeded"))

        for name, ext, data, expect_ok, expect_kind in bombs:
            p = os.path.join(tmp, f"{name}{ext}")
            with open(p, "wb") as f:
                f.write(data)
            t0 = time.perf_counter()
            try:
                r = subprocess.run([blood_cli, p], capture_output=True, text=True, timeout=15.0)
                dt = (time.perf_counter() - t0) * 1000.0
                lines = r.stdout.strip().splitlines()
                line = lines[-1] if lines else "{}"
                try:
                    parsed = json.loads(line)
                except json.JSONDecodeError:
                    parsed = None
                raw_kind = parsed.get("kind") if isinstance(parsed, dict) else None
                kind_ok_type = isinstance(raw_kind, str)
                kind_short = raw_kind.removeprefix("Kind.") if kind_ok_type else ""
                ok = r.returncode == 0
                ok_json = isinstance(parsed, dict) and (parsed.get("ok") is expect_ok)
                kind_ok = kind_ok_type and ((expect_kind is None) or (kind_short == expect_kind))
                status = "PASS" if (ok_json and r.returncode in VALID_RCS and ok == expect_ok and kind_ok) else "FAIL"
                print(f"  {status:4s} {name:24s} rc={r.returncode} time={dt:7.1f} ms  out={line[:100]}")
                results.append((name, status, r.returncode, round(dt, 1), line[:140]))
            except subprocess.TimeoutExpired:
                print(f"  FAIL {name:24s} TIMEOUT > 15s")
                results.append((name, "TIMEOUT", -1, 15000.0, ""))
    return results


def main() -> None:
    ap = argparse.ArgumentParser(description="Structural fuzzer and resource bomb suite.")
    ap.add_argument("--blood-cli", required=True)
    ap.add_argument("--samples-dir", default=None, help="Path to glTF-Sample-Assets/Models")
    ap.add_argument("--synthetic-dir", default=None, help="Path to generated synthetic fixtures")
    ap.add_argument("--crash-dir", default=None, help="Directory for saving crash repros (defaults to temp dir)")
    ap.add_argument("--cases", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=20261227)
    ap.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 4))
    ap.add_argument("--bombs-only", action="store_true")
    ap.add_argument("--out-json", default=None)
    args = ap.parse_args()

    if not os.path.isfile(args.blood_cli):
        print(f"ERROR: --blood-cli missing: {args.blood_cli}", file=sys.stderr)
        sys.exit(2)

    bomb_res = run_bombs(os.path.abspath(args.blood_cli))
    fuzz_res = None
    if not args.bombs_only:
        if args.cases <= 0:
            print("ERROR: --cases must be > 0", file=sys.stderr)
            sys.exit(2)
        if not args.samples_dir or not os.path.isdir(args.samples_dir):
            print(f"ERROR: --samples-dir missing: {args.samples_dir}", file=sys.stderr)
            sys.exit(2)
        if not args.synthetic_dir or not os.path.isdir(args.synthetic_dir):
            print(f"ERROR: --synthetic-dir missing: {args.synthetic_dir}", file=sys.stderr)
            sys.exit(2)

        seed_paths = [os.path.join(args.samples_dir, rel) for rel in SAMPLE_SEED_RELS] + [
            os.path.join(args.synthetic_dir, rel) for rel in SYNTH_SEED_RELS
        ]
        missing = [p for p in seed_paths if not os.path.isfile(p)]
        if missing:
            print(f"ERROR: missing fuzz seed files: {missing}", file=sys.stderr)
            sys.exit(2)

        loaded = []
        for sp in seed_paths:
            with open(sp, "rb") as f:
                raw = f.read()
            if sp.endswith(".glb"):
                doc, bn = split_glb(raw)
                loaded.append((True, doc, bn, raw))
            else:
                doc = json.loads(raw.decode("utf-8"))
                loaded.append((False, doc, b"", raw))

        workers = max(1, min(args.workers, args.cases))
        per = args.cases // workers
        rem = args.cases - per * workers
        tasks = [(w, per + (1 if w < rem else 0), args.seed) for w in range(workers)]
        print(f"\n=== Structural Fuzzing ({args.cases} mutations across {workers} workers, seed={args.seed}) ===")
        t0 = time.perf_counter()
        with mp.Pool(workers, initializer=_init_worker, initargs=(loaded, os.path.abspath(args.blood_cli))) as pool:
            outs = pool.map(_run_batch, tasks)
        dt = time.perf_counter() - t0
        ok_tot = sum(o[0] for o in outs)
        err_tot = sum(o[1] for o in outs)
        all_crashes = [c for o in outs for c in o[2]]
        saved_crash_dir = None
        if all_crashes:
            saved_crash_dir = args.crash_dir or tempfile.mkdtemp(prefix="blood_gltf_crashes_")
            os.makedirs(saved_crash_dir, exist_ok=True)
            for idx, (tag, _wid, _ci, ext, data) in enumerate(all_crashes[:20]):
                cp = os.path.join(saved_crash_dir, f"crash_{idx}_{tag.replace('=', '_')}{ext}")
                with open(cp, "wb") as f:
                    f.write(data)
            print(f"Saved crash samples to: {saved_crash_dir}", file=sys.stderr)
        print(f"Fuzz done in {dt:.1f}s ({args.cases / max(dt, 1e-6):.0f} cases/s): accepted={ok_tot} rejected={err_tot} crashes={len(all_crashes)}")
        fuzz_res = {
            "cases": args.cases,
            "seed": args.seed,
            "seconds": round(dt, 1),
            "accepted": ok_tot,
            "rejected": err_tot,
            "crashes": len(all_crashes),
            "crash_dir": saved_crash_dir,
        }

    if args.out_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump({"bombs": bomb_res, "fuzz": fuzz_res}, f, indent=2)
        print("Wrote:", args.out_json)

    bad_bombs = (not bomb_res) or any(b[1] != "PASS" for b in bomb_res)
    bad_fuzz = bool(fuzz_res and (fuzz_res["crashes"] > 0 or (fuzz_res["accepted"] + fuzz_res["rejected"]) != fuzz_res["cases"]))
    sys.exit(1 if (bad_bombs or bad_fuzz) else 0)


if __name__ == "__main__":
    main()
