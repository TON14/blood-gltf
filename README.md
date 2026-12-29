# gltf

[![CI](https://github.com/TON14/blood-gltf/actions/workflows/ci.yml/badge.svg)](https://github.com/TON14/blood-gltf/actions/workflows/ci.yml)
[![Conformance](https://github.com/TON14/blood-gltf/actions/workflows/conformance.yml/badge.svg)](https://github.com/TON14/blood-gltf/actions/workflows/conformance.yml)
[![Benchmarks](https://github.com/TON14/blood-gltf/actions/workflows/benchmarks.yml/badge.svg)](https://github.com/TON14/blood-gltf/actions/workflows/benchmarks.yml)
[![BloodPkg](https://bloodpkg.org/badge/ton14/blood-gltf.svg)](https://bloodpkg.org/pkg/ton14/blood-gltf/)

Pure-Blood, zero-FFI, zero-`unsafe` **glTF 2.0 / GLB** library (`namespace gltf`, `caps: []`, `0` WASM imports) with built-in pure-Blood meshopt (`TON14/blood-meshopt`) and Draco (`TON14/blood-draco`) decoding, verified differentially against official Khronos conformance suites (**975** official files total), C `cgltf` numeric extraction, `numpy` Appendix C math, and all **18** official Khronos Draco sample assets.

## Blood Language Features Demonstrated

- **Portable SIMD (`std.simd.f32x4`)** — [`accessor_simd.blood`](accessor_simd.blood) accelerates tightly packed `VEC2`/`VEC3`/`VEC4` extraction and zero-alloc `mesh_bounds_vec3_f32_simd` (using strictly NaN-propagating `reduce_add(sub(x, x)) != 0.0f32` instead of LLVM `minnum`/`maxnum` which swallows NaN).
- **Zero-copy borrowed views (`[u8]` slices, zero lifetimes)** — [`glb.blood`](glb.blood) provides `parse_glb_view` and `parse_glb_document_view` verified `@budget(max_heap_allocs: 0, max_buffer_copies: 0)` in [`showcase_tests.blood`](showcase_tests.blood).
- **Structured parallelism (`std.tasks.par_map_dynamic`)** — [`draco_decode.blood`](draco_decode.blood) provides `decompress_draco_meshes_par` (`needs { std.tasks.Tasks }`, library remains `caps: []`): full document-order pre-scan validation, `O(1)` bufferView deduplication/caching, cumulative encoded snapshot cap (`<= limits.max_bin_bytes`) blocking overlapping K× memory amplification, per-worker `rem_bytes / unique_bvs.len()` budget with sequential retry on `.LimitExceeded`, and strict document-order materialization.
- **Effect-based pluggable I/O (`service ResourceLoader`)** — [`resource.blood`](resource.blood) decodes multi-file `.gltf` scenes without granting filesystem or network caps to the library (`caps: []`).
- **Model checking & property testing (`pkg/verify`)** — [`showcase_tests.blood`](showcase_tests.blood) proves `Document` mutation `encode → parse → validate → encode` idempotence via `verify.spec` + `sp.explore(...)` and fuzzes GLB parsing (`test_deps: [Dep { name: "verify", source: .Blood }]`, `test_caps: [.Fs, .Scheduler]`).
- **Built-in benchmarking (`blood bench`)** — [`gltf_bench.blood`](gltf_bench.blood) measures accessor extraction, SIMD mesh bounds, GLB parse/validate, `world_matrices`, and `encode_document` with deterministic last-iteration checksums.
- **Strict static discipline** — [`blood-lint.json`](blood-lint.json) (`{"lexicon": true}`) passes with `0` findings and `0` library dead definitions (`blood lint --dead`).

## Verified Correctness

| Check | Result |
|---|---|
| `KhronosGroup/glTF-Asset-Generator` `Output/Positive` / `Output/Negative` | **202 / 202** & **14 / 14 PASS** *(3 skipped by validator itself)* |
| `KhronosGroup/glTF-Sample-Assets` (**157 models**, all 16 variants + 24 bundled) | **377 / 377 PASS (0 FAIL)** *(meshopt sample models: 6 / 6)* |
| Lossless round-trip (`encode_document` / `encode_glb_with_chunks`) → `gltf-validator` + structural digest diff | **377 / 377 PASS (0 semantic diffs)** |
| `KHR_draco_mesh_compression` (all **18** Khronos Draco models) | **18 / 18 PASS (377 prims, 672,010 positions, 2,765,346 indices)** |
| Numeric parity (`conformance/judge/verify_numeric.py` vs `cgltf` + `numpy`) | **386 models, 0 FAIL** *(99,224 accessors, 23,088 uint arrays, 24,180 bounds, 196 skins, 3,266 anim channels, 270 tex transforms)* |
| Deep value-level round-trip & idempotence (`verify_deep_roundtrip.py`) | **386 / 386 PASS** *(0 diffs, 0 non-idempotent)* |
| Exact error-code parity vs `glTF-Validator` (`verify_deep_roundtrip.py`, tightened `CODE_MAP`, 3 single-hit `EXTRA_CODE_RULES`) | **243 exact_code_match, 130 both_ok, 9 known_strictness_diff, 0 unmapped, 0 wrong_reason, 0 false_accept** |
| Hostile resource bombs & structural fuzzing (`fuzz_and_bombs.py`, seed `20261227`) | **7 / 7 bombs PASS; 20,000 fuzz cases, 0 crashes** |
| `blood check`, `blood lint`, `blood lint --dead` | **0 errors, 0 findings, 0 lib dead defs** |
| `blood test` / `blood test --release` | **74 / 74 PASS** / **73 / 73 PASS** *(1 VM-only `std.Tape` property test refused in native release)* |
| WASM smoke `cdylib` (`wasm32-unknown-unknown --emit cdylib --release --opt z`) | **0 imports, 779,457 B raw / 226,272 B gzip (`-9`)** |
| WASM bench `cdylib` (`--release --opt z`) | **0 imports, 445,321 B raw / 121,498 B gzip (`-9`)** |

## Verified Performance

### `blood bench --samples 12` (BEFORE → AFTER SIMD / zero-alloc, Linux `x86_64`, Blood `0.0.25`)

| Benchmark | BEFORE | AFTER | Speedup | Heap Allocs |
|---|---:|---:|---:|---:|
| `bench_accessor_vec3_30k` | 155.8 µs | **14.0 µs** | **11.1×** | 1 |
| `bench_mesh_bounds_30k` | 201.7 µs | **13.5 µs** | **14.9×** | **0 (zero-alloc)** |
| `bench_parse_validate_glb_30k` | 448.7 µs | **401.2 µs** | **1.12×** | 705 → 458 |
| `bench_encode_document_64` | 13.0 µs | **12.4 µs** | 1.05× | 107 |
| `bench_world_matrices_256` | 2.88 µs | 2.98 µs | ~1.0× | 4 |

### Warm In-Process Parse + Validate (`bench/run.py`, schema `blood-bench-v1`, 16-core Linux `x86_64`)

*(Compares zero-copy `parse_glb_document_view` against C `cgltf` `-O3`, pure-Rust `gltf` `--release` / `-C overflow-checks=yes`, and Node.js/V8 WASM `0` imports. Throughput reports total GLB bytes ÷ parse time because zero-copy view parsing does not copy embedded image/BIN payloads; all targets agree on exact structural digests.)*

| Model | `cgltf_o3` | `rust_gltf_rel` | `rust_gltf_checked` | **Blood `--release`** | **Blood WASM (V8)** |
|---|---:|---:|---:|---:|---:|
| `Duck.glb` (0.11 MB) | 0.007 ms | 0.005 ms | 0.011 ms | **0.036 ms** | 0.178 ms |
| `AlphaBlendModeTest.glb` (2.84 MB) | 0.039 ms | 0.033 ms | 0.034 ms | **0.244 ms** | 0.815 ms |
| `DamagedHelmet.glb` (3.60 MB) | 0.006 ms | 0.005 ms | 0.005 ms | **0.040 ms** | 0.200 ms |
| `BarramundiFish.glb` (11.91 MB) | 0.012 ms | 0.004 ms | 0.004 ms | **0.032 ms** | 0.157 ms |
| `ABeautifulGame.glb` (40.99 MB) | 0.067 ms | `rc=101` *(failed)* | `rc=101` *(failed)* | **0.386 ms** | 1.593 ms |
| `NodePerformanceTest.glb` (36.23 MB) | 90.293 ms | `rc=101` *(failed)* | `rc=101` *(failed)* | **183.774 ms** | 399.508 ms |

## Reproduce Locally

```sh
blood check && blood lint && blood test
blood bench --samples 12
python3 conformance/run.py --fetch
python3 bench/run.py --fetch --rust
```

Workflows: [`.github/workflows/ci.yml`](.github/workflows/ci.yml), [`.github/workflows/conformance.yml`](.github/workflows/conformance.yml), [`.github/workflows/benchmarks.yml`](.github/workflows/benchmarks.yml).

## Scope & Limitations

- **Deterministic SipHash key under `caps: []`:** [`parse/parse.blood`](parse/parse.blood) uses `std.SecureMap.with_key` with a fixed public `SipKey` because `std.SecureMap.new()` requires `std.sys.Random`. It keeps `caps: []` deterministic, but is **not** cryptographically secret against offline collision precomputation.
- **Meshopt byte-exact differential suite:** `blood-gltf` validates schema, loading, and round-trip of the 6 `glTF-Meshopt*` sample models; the standalone byte-exact C++ `zeux/meshoptimizer v1.3` differential suite (86/86 Khronos bufferViews, 5,671/5,671 total) runs in [`TON14/blood-meshopt`](https://github.com/TON14/blood-meshopt).
- **Documented strictness differences (9 / 382 `glTF-Validator` cases, 0 false accepts):** Enumerated in [`conformance/judge/expected_strictness_diffs.json`](conformance/judge/expected_strictness_diffs.json).
- **`cgltf` signed-norm clamping quirk:** `verify_numeric.py` clamps `cgltf`'s reference output per glTF 2.0 §3.6.2.1; `blood-gltf` clamps both signed normalized `BYTE` and `SHORT`.
- **Blender parity:** `conformance/judge/blender_check.py` is optional (`--with-blender`).
- **Rust `gltf` crate failures:** On `ABeautifulGame.glb` and `NodePerformanceTest.glb`, the `rust_gltf` benchmark harness exited `rc=101`; `blood-gltf` and `cgltf` both completed with matching digests.

## Architecture

- [`types.blood`](types.blood), [`extensions.blood`](extensions.blood) — data model, 17 typed `KHR_*` extensions
- [`glb.blood`](glb.blood) — GLB 2.0 container parser/encoder + zero-copy view APIs
- [`data_uri.blood`](data_uri.blood), [`resource.blood`](resource.blood), [`draco_decode.blood`](draco_decode.blood) — RFC 2397 `data:` URIs, `service ResourceLoader`, pure-Blood sequential/parallel `KHR_draco_mesh_compression`
- [`parse/parse.blood`](parse/parse.blood), [`parse/sections.blood`](parse/sections.blood), [`parse/validate.blood`](parse/validate.blood) — strict JSON parser & `validate_with_limits`
- [`validate_buffers.blood`](validate_buffers.blood) — buffer-level & image container validator
- [`accessor.blood`](accessor.blood), [`accessor_simd.blood`](accessor_simd.blood) — typed readers & SIMD fast paths
- [`scene.blood`](scene.blood), [`animate.blood`](animate.blood), [`geometry.blood`](geometry.blood), [`encode.blood`](encode.blood) — scene graph, animation sampling, geometry helpers, validated serializer

## License

MIT (`blood-gltf` library source). Bundled test fixtures in `testdata/` retain their upstream Khronos licenses; see [`testdata/NOTICE.md`](testdata/NOTICE.md).
