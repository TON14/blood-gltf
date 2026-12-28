# gltf

[![CI](https://github.com/TON14/blood-gltf/actions/workflows/ci.yml/badge.svg)](https://github.com/TON14/blood-gltf/actions/workflows/ci.yml)
[![Conformance](https://github.com/TON14/blood-gltf/actions/workflows/conformance.yml/badge.svg)](https://github.com/TON14/blood-gltf/actions/workflows/conformance.yml)

Pure-Blood, zero-FFI, zero-`unsafe` **glTF 2.0 / GLB** library (`namespace gltf`, `caps: []`) with built-in pure-Blood meshopt (`TON14/blood-meshopt`) and Draco (`TON14/blood-draco`) decoding, verified differentially against official Khronos conformance suites (**975** official files total), C `cgltf` numeric extraction, `numpy` Appendix C math, and all **18** official Khronos Draco sample assets.

## Why CI & Conformance Exist

- **CI (`.github/workflows/ci.yml`)** runs on every push and PR to `main` using the SHA256-verified Blood toolchain pinned in [`conformance/pinned-commits.json`](conformance/pinned-commits.json): `blood check`, `blood lint`, `blood test`, `blood test -k "property" --seeds 1000`, and a `wasm32-unknown-unknown --emit cdylib --release --opt z` zero-import smoke check (`conformance/wasm_smoke` + `conformance/check_wasm_imports.py`) to guarantee `blood-gltf` never acquires host/FFI imports.
- **Conformance (`.github/workflows/conformance.yml`)** runs on manual dispatch, weekly schedule, and `v*` release tags (attaching `conformance-report.json` to releases). It fetches pinned Khronos/cgltf/validator commits into a temp cache and runs the full differential oracle, numeric parity, value-level round-trip idempotence, error-code parity, Draco decoding, hostile resource bombs, and structural fuzzing against the live repository sources.

### Reproduce Conformance Locally

```sh
python3 conformance/run.py --fetch
```

Or pass pre-fetched local directories via `--samples-dir`, `--asset-gen-dir`, `--validator-test-dir`, `--validator-node-modules`, `--cgltf-dir`, and `--synthetic-dir` (see `python3 conformance/run.py --help`). For the WASM zero-import smoke build alone:

```sh
python3 conformance/run.py --wasm-smoke-only --wasm-out /tmp/gltf_smoke.wasm
```

## Conformance & Verification (`v0.7.0`)

| Check | Result |
|---|---|
| `KhronosGroup/glTF-Asset-Generator` `Output/Positive` | **202 / 202 PASS** *(1 skipped by validator)* |
| `KhronosGroup/glTF-Asset-Generator` `Output/Negative` | **14 / 14 PASS** *(2 skipped by validator)* |
| `KhronosGroup/glTF-Sample-Assets` (**all 157 models**, all 16 variants + 24 bundled) | **377 / 377 PASS (0 FAIL)** *(meshopt sample models: 6 / 6)* |
| Lossless round-trip (`encode_document` / `encode_glb_with_chunks`) → `gltf-validator` + structural digest diff | **377 / 377 PASS (0 semantic diffs)** |
| `KHR_draco_mesh_compression` (`glTF-Sample-Assets`, all **18** Draco models incl. `ABeautifulGame.glb`, `CarConcept.gltf`, `MorphPrimitivesTest.gltf`) | **18 / 18 PASS (377 prims, 672,010 positions, 2,765,346 indices)** (`validate_with_limits`, `validate_buffers`, `encode_document` re-parse & re-validate, zero Draco remnants) |
| `glTF-Validator` `test/base` (263 cases) | **258 / 263 MATCH** *(0 false accepts; 5 documented strictness diffs below)* |
| `glTF-Validator` `test/ext` (16 typed `KHR_*`, 89 cases) | **86 / 89 MATCH** *(0 false accepts; 3 documented strictness diffs below)* |
| `glTF-Validator` `test/ext` (other 6 exts incl. `KHR_animation_pointer`, 30 cases) | **29 / 30 MATCH** *(0 false accepts; 1 documented strictness diff below)* |
| Numeric parity (`conformance/judge/verify_numeric.py` vs `cgltf` + `numpy`) | **386 models, 0 FAIL** *(99,224 accessors, 23,088 uint arrays, 386 world mats, 24,180 mesh bounds, 196 skins [2 codec-skipped], 3,266 anim channels, 270 tex transforms, 239 smooth normals/AABBs, 2 signed-norm clamps)* |
| Deep value-level round-trip & idempotence (`verify_deep_roundtrip.py`) | **386 / 386 PASS** *(0 diffs, 0 non-idempotent)* |
| Error-code parity vs `glTF-Validator` (`verify_deep_roundtrip.py`) | **164 exact, 130 both_ok, 9 known strict, 0 unexpected, 0 false_accept, 0 wrong_reason** *(79 validator cases with unmapped error codes; both reject)* |
| Hostile resource bombs (`fuzz_and_bombs.py`) | **7 / 7 PASS** *(0 timeouts)* |
| Structural fuzzing (`fuzz_and_bombs.py`, seed `20261227`) | **20,000 cases, 0 crashes** *(2,664 accepted, 17,336 rejected)* |
| `blood test` (unit, Khronos, extensions, meshopt E2E, Draco E2E & negative controls, `KHR_animation_pointer`, mutation round-trip, `validate_buffers`, adversarial, property) | **64 / 64 PASS** (0 fail / skip / refuse) |
| `blood test -k "property" --seeds 1000` | **1,000 / 1,000 PASS** |
| `blood check` & `blood lint` (`{"lexicon": true}`) | **0 errors, 0 findings** |
| `wasm32-unknown-unknown --emit cdylib --release --opt z` (`conformance/wasm_smoke`: `parse`, `resolve_all_buffers_and_draco`, `validate_with_limits`, `validate_buffers`, `encode_document`) | **761,614 B (743.8 KiB) raw / 220,002 B (214.8 KiB) gzip -9, 0 imports** |
| `wasm32-wasip1 --opt z` (`v0.6.0` baseline: `parse` + `resolve_all_buffers` + `world_matrices` + `encode_document` + `sample_vec3`) | **547,909 B (535.1 KB) raw / 159,909 B (156.2 KB) gzip** |

### Documented Strictness Differences vs `gltf-validator 2.0.0-dev.3.10` (9 of 382 cases, 0 false accepts)

Enumerated in [`conformance/judge/expected_strictness_diffs.json`](conformance/judge/expected_strictness_diffs.json). All 9 are cases where `blood-gltf` **rejects** inputs that `gltf-validator` only warns on or allows as forward-compat placeholders:

| Suite | Case (relative to `glTF-Validator/test/`) | Error Kind | Reason |
|---|---|---|---|
| `test/base` | `base/data/accessor/unknown_type.gltf` | `InvalidValue` | Rejects unknown `accessor.type` instead of warning |
| `test/base` | `base/data/buffer/data_uri.glb` | `InvalidBase64` | Rejects non-base64 `data:` URI header on buffer |
| `test/base` | `base/data/buffer/valid_placeholder.glb` | `MissingField` | Rejects non-zero buffer without `uri` or meshopt `fallback: true` in GLB |
| `test/base` | `base/data/glb/extra_data.glb` | `LengthMismatch` | Rejects trailing bytes past declared GLB header length |
| `test/base` | `base/data/json/integer_written_as_float.gltf` | `InvalidJson` | Rejects float literal (e.g. `1.0`) where integer JSON token is expected |
| `test/ext` (16 typed `KHR_*`) | `ext/KHR_lights_punctual/data/light/directional_light_with_range.gltf` | `InvalidValue` | Rejects `range` property on directional light |
| `test/ext` (16 typed `KHR_*`) | `ext/KHR_lights_punctual/data/light/unknown_type.gltf` | `InvalidValue` | Rejects unknown `KHR_lights_punctual` light type |
| `test/ext` (16 typed `KHR_*`) | `ext/KHR_node_visibility/data/node/unexpected_extension.gltf` | `InvalidValue` | Rejects `KHR_node_visibility` placed on `materials` |
| `test/ext` (other 6 exts) | `ext/KHR_animation_pointer/data/animation/channel/target/missing_extension_declaration.gltf` | `UnsupportedExtension` | Rejects animation target path `'pointer'` without `KHR_animation_pointer` in `extensionsUsed` |

### Scope & Known Limits

- **Meshopt byte-exact reference:** `conformance/run.py` validates schema, loading, and round-trip of the 6 `glTF-Meshopt*` sample models; the earlier `v0.6.0` byte-exact decompression comparison (86 / 86 bufferViews vs C++ `zeux/meshoptimizer v1.3`) is not re-run by `conformance/run.py` because `meshoptimizer` is not cloned in CI.
- **Validator error-code mapping:** All 382 `glTF-Validator` cases match (or are one of the 9 stricter rejections above) with 0 false accepts; 79 validator cases have unmapped error codes in `verify_deep_roundtrip.py`'s `CODE_MAP` (both `blood-gltf` and `gltf-validator` reject those cases).
- **`cgltf` signed-norm clamping quirk:** Upstream `cgltf.h` omits `[-1.0, 1.0]` clamping for signed normalized `BYTE`/`SHORT` (`-128/127`, `-32768/32767`); `verify_numeric.py` clamps `cgltf`'s reference output per glTF 2.0 §3.6.2.1 and confirms `blood-gltf` clamps both (`norm_all_types.glb`).
- **Asset-Generator skips:** `gltf-validator` itself rejects 1 `Output/Positive` and 2 `Output/Negative` fixtures, so those 3 are skipped by the differential suite.
- **Blender parity:** `conformance/judge/blender_check.py` is optional (`--with-blender`) and not run in GitHub Actions.

### Release CLI Throughput (cold spawn + disk read + GLB parse + validate + deep extraction + `validate_buffers` + `validate_image_bytes`)

- `Duck.glb` (0.11 MB): **1.49 ms** (best 1.11 ms)
- `AlphaBlendModeTest.glb` (2.84 MB): **9.63 ms** (**295 MB/s**)
- `DamagedHelmet.glb` (3.60 MB): **12.60 ms** (**286 MB/s**)
- `BarramundiFish.glb` (11.91 MB): **29.70 ms** (**401 MB/s**)
- `ABeautifulGame.glb` (40.99 MB): **146.63 ms** (**280 MB/s**)
- `NodePerformanceTest.glb` (36.23 MB): **405.53 ms** (**89 MB/s**, massive scene hierarchy)

## Install

```sh
blood pkg add github:TON14/blood-gltf@v0.7.0
```

## Quick Start

```blood
let limits = gltf.Limits.default()
let (doc, bin) = gltf.parse_glb_document(glb_bytes, limits)?
let bufs = gltf.resolve_all_buffers(doc, bin.view_of(), limits)?
gltf.validate_buffers(doc, bufs.view_of(), limits)?
let positions = gltf.accessor_vec3_in(doc, bufs.view_of(), 0, limits)?
let indices = gltf.accessor_indices_in(doc, bufs.view_of(), 1, limits)?
let worlds = gltf.world_matrices(doc)?
```

### Multi-file `.gltf` via pluggable `ResourceLoader` (`caps: []`)

```blood
let doc = gltf.parse(json_bytes, limits)?
let buffers = provide { MyFsLoader } {
    gltf.resolve_all_buffers_with(doc, [], limits)?
}
```

`sanitize_relative_uri` percent-decodes relative POSIX paths, normalizes `./` segments, and blocks schemes, control bytes, double-encoded `%`, queries/fragments, backslashes, trailing spaces/dots, and `..` traversal.

### Animation Sampling

```blood
let pos = gltf.sample_vec3(times, positions, .CubicSpline, t_sec)?
let rot = gltf.sample_quat(times, rotations, .Linear, t_sec)?   // shortest-path slerp
let w = gltf.sample_weights(times, weights, .Step, target_count, t_sec)?
```

### Mutation & Lossless Re-encoding

`encode_document` and `encode_document_glb` validate via `validate_with_limits` and regenerate typed `KHR_*` extension JSON fragments from in-memory struct fields (`lights`, `material_variants`, `visible`, `materials[].ext.*`, `TextureInfo.transform`, `basisu_source`, `meshopt`, `draco`, `variant_mappings`, `target_pointer`) while preserving unknown vendor extension keys verbatim with zero duplicate keys.

## Supported Khronos 2.0 Extensions

- **Typed parse + validation + mutation re-encoding (17):** `KHR_texture_transform` (+ `texture_transform_mat3`), `KHR_lights_punctual`, `KHR_node_visibility`, `KHR_mesh_quantization`, `KHR_animation_pointer`, `KHR_materials_unlit`, `KHR_materials_emissive_strength`, `KHR_materials_ior`, `KHR_materials_dispersion`, `KHR_materials_clearcoat`, `KHR_materials_sheen`, `KHR_materials_specular`, `KHR_materials_transmission`, `KHR_materials_volume`, `KHR_materials_iridescence`, `KHR_materials_anisotropy`, `KHR_materials_variants`.
- **Built-in pure-Blood decoding:**
  - `KHR_meshopt_compression` & `EXT_meshopt_compression` (via `TON14/blood-meshopt@v0.1.0`): `is_meshopt_fallback_buffer`, `decompress_meshopt_buffers`; `resolve_all_buffers` and `resolve_all_buffers_with` decompress fallback buffers transparently, while `validate_buffers` continues skipping `bv.meshopt` bounds because lossy filters may shift `min`/`max`.
  - `KHR_draco_mesh_compression` (via `TON14/blood-draco@v0.1.0`): `decompress_draco_meshes`, `resolve_all_buffers_and_draco`, `resolve_all_buffers_and_draco_with` decode each unique Draco `bufferView` once into an appended 4-byte-aligned buffer, widen `u8`/`u16` indices past primitive-restart sentinels, recompute `min`/`max`, enforce strict accessor/ownership/type checks, and strip `KHR_draco_mesh_compression` while preserving sibling extensions.
- **Metadata + hook points (pure Blood, no bundled C/C++ codecs):** `KHR_texture_basisu` (KTX2).
- **Unknown extensions & `extras`:** Preserved verbatim via validated raw JSON across core structs (including `TextureInfo`, `NormalTextureInfo`, `OcclusionTextureInfo`, `AnimationChannel`, and `AnimationChannelTarget`), with recursive duplicate-key validation (depth-bounded at 64).

## Capabilities & Safety

- **Library `caps: []`** (zero filesystem, network, clock, or FFI access; `test_caps: [.Fs]` is test-only).
- **GLB 2.0 §4.4.3 compliant:** preserves well-formed 4-byte-aligned unknown extension chunks in `Glb.extra_chunks`; rejects unaligned/truncated chunks, duplicate JSON/BIN, invalid UTF-8, and trailing garbage.
- **Strict structural & binary validation:** `validate_with_limits` (duplicate JSON keys, `EMPTY_ENTITY`, `ExtSlot` placement, `extensionsRequired ⊆ extensionsUsed`, `MAT2`/`MAT3` tight last-element spans & `% comp_size` alignment per §3.6.2.4, distinct vertex-accessor `byteStride`, scale-invariant TRS `node.matrix`, memoized `O(N)` forest/skin root checks, `KHR_*` ranges) + optional `validate_buffers` (`min`/`max`, finite floats, normalized quats/`NORMAL`/`TANGENT`, `COLOR_n` clamping, `JOINTS_n`/`WEIGHTS_n`, `IBM` bottom row, primitive-restart sentinel) + `validate_image_bytes` (PNG/JPEG/WebP/KTX2 framing).

## Architecture

- `types.blood`, `extensions.blood` — data model, typed `KHR_*` extensions, `is_meshopt_fallback_buffer`
- `glb.blood` — GLB 2.0 container parser/encoder (§4.4.3)
- `data_uri.blood`, `resource.blood`, `draco_decode.blood` — RFC 2397 `data:` URIs, `service ResourceLoader`, and pure-Blood `KHR_draco_mesh_compression` decoding
- `parse/{parse,sections,validate}.blood` — strict JSON parser, `ExtSlot` placement & authoritative `validate_with_limits`
- `validate_buffers.blood` — buffer-level & image container validator (`validate_buffers`, `validate_image_bytes`)
- `accessor.blood` — deduplicated single- & multi-buffer typed readers (`scalar`, `vec2/3/4`, `mat2/3/4`, `joints`, `indices`, `sparse`, normalized ints, `accessor_tight_elem_size`)
- `scene.blood`, `animate.blood`, `geometry.blood` — `world_matrices`, `skin_matrices`, `mesh_bounds`, animation sampling, smooth normals, `transform_aabb`
- `encode.blood` — validated serializer with typed `KHR_*` extension merging & unknown-key preservation
- `conformance/` — pinned upstream manifest (`pinned-commits.json`), WASM zero-import smoke package & checker, `cgltf_dump.c`, and differential judge suite (`run.py`, `judge/*`)

## License

The `blood-gltf` library source code is licensed under [MIT](LICENSE). Bundled test fixtures in `testdata/` originate from `KhronosGroup/glTF-Sample-Assets` and retain their original upstream licenses (CC0, CC-BY 4.0, SCEA Shared Source License 1.0, and trademark notices); see [testdata/NOTICE.md](testdata/NOTICE.md).
