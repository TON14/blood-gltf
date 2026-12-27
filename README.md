# gltf

Pure-Blood, zero-FFI, zero-`unsafe` **glTF 2.0 / GLB** library (`namespace gltf`, `caps: []`) verified differentially against official Khronos conformance suites.

## Conformance & Verification

| Check | Result |
|---|---|
| `KhronosGroup/glTF-Asset-Generator` `Output/Positive` | **202 / 202 PASS** |
| `KhronosGroup/glTF-Asset-Generator` `Output/Negative` | **14 / 14 PASS** |
| `KhronosGroup/glTF-Sample-Assets` (core, heavy & `KHR_*` models) | **44 / 44 PASS** |
| Lossless `encode_document_glb` → official `gltf-validator 2.0.0-dev.3.10` | **35 / 35 PASS** |
| `blood test` (unit, Khronos, extensions, animation, adversarial, property) | All green (0 fail / skip / refuse) |
| `blood test -k "property" --seeds 500` | **500 / 500 PASS** |
| `blood check` & `blood lint` (`{"lexicon": true}`) | **0 errors, 0 findings** |
| `wasm32-wasip1 --opt z` (`parse` + `world_matrices` + `encode_document` + `sample_vec3`) | **385 KB raw / 120 KB gzip** |

### Release CLI Throughput (cold spawn + disk read + parse + validate + `world_matrices`)

- `Duck.glb` (0.11 MB): **1.65 ms** (best 1.34 ms)
- `AlphaBlendModeTest.glb` (2.84 MB): **6.34 ms** (**448 MB/s**)
- `DamagedHelmet.glb` (3.60 MB): **7.77 ms** (**463 MB/s**)
- `BarramundiFish.glb` (11.91 MB): **34.03 ms** (**350 MB/s**, best 23.75 ms)

## Install

```sh
blood pkg add github:<your-user>/blood-gltf@v0.4.0
```

## Quick Start

```blood
let limits = gltf.Limits.default()
let (doc, bin) = gltf.parse_glb_document(glb_bytes, limits)?
let positions = gltf.accessor_vec3(doc, bin.view_of(), 0, limits)?
let indices = gltf.accessor_indices(doc, bin.view_of(), 1, limits)?
let worlds = gltf.world_matrices(doc)?
```

### Multi-file `.gltf` via pluggable `ResourceLoader` (`caps: []`)

```blood
let doc = gltf.parse(json_bytes, limits)?
let buffers = provide { MyFsLoader } {
    gltf.resolve_all_buffers_with(doc, [], limits)?
}
```

`sanitize_relative_uri` percent-decodes relative POSIX paths and blocks schemes, control bytes, double-encoded `%`, queries/fragments, backslashes, trailing spaces/dots, and `..` traversal.

### Animation Sampling

```blood
let pos = gltf.sample_vec3(times, positions, .CubicSpline, t_sec)?
let rot = gltf.sample_quat(times, rotations, .Linear, t_sec)?   // shortest-path slerp
let w = gltf.sample_weights(times, weights, .Step, target_count, t_sec)?
```

## Supported Khronos 2.0 Extensions

- **Typed parse + validation:** `KHR_texture_transform` (+ `texture_transform_mat3`), `KHR_lights_punctual`, `KHR_node_visibility`, `KHR_mesh_quantization`, `KHR_materials_unlit`, `KHR_materials_emissive_strength`, `KHR_materials_ior`, `KHR_materials_dispersion`, `KHR_materials_clearcoat`, `KHR_materials_sheen`, `KHR_materials_specular`, `KHR_materials_transmission`, `KHR_materials_volume`, `KHR_materials_iridescence`, `KHR_materials_anisotropy`, `KHR_materials_variants`.
- **Metadata + hook points (pure Blood, no bundled C codecs):** `KHR_draco_mesh_compression`, `EXT_meshopt_compression`, `KHR_texture_basisu`.
- **Unknown extensions & `extras`:** Preserved verbatim via validated raw JSON on `Document`, `Asset`, `Scene`, `Node`, `Mesh`, `Primitive`, `Material`, `PbrMetallicRoughness`, `TextureInfo`, `NormalTextureInfo`, `OcclusionTextureInfo`, `Texture`, `Sampler`, `Image`, `Camera`, `Skin`, `Animation`, `Buffer`, `BufferView`, and `Accessor`.

## Capabilities & Safety

- **Library `caps: []`** (zero filesystem, network, clock, or FFI access; `test_caps: [.Fs]` is test-only).
- **GLB 2.0 §4.4.3 compliant:** preserves well-formed 4-byte-aligned unknown extension chunks in `Glb.extra_chunks`; rejects unaligned/truncated chunks, duplicate JSON/BIN, invalid UTF-8, and trailing garbage.
- **Strict validation:** duplicate JSON key rejection, overflow-checked offset/stride math, 4-byte `MAT2`/`MAT3` column padding (§3.6.2.4), `primitive.indices` primitive-restart rejection (§3.7.2.1), `sparse` overrides across all readers with strictly increasing indices, normalized integer decoding (§3.11), forest/tree hierarchy, `NaN`-safe `keyframe_interval`/`mesh_bounds`/`compute_smooth_normals`.

## Architecture

- `types.blood`, `extensions.blood` — data model & typed `KHR_*` extensions
- `glb.blood` — GLB 2.0 container parser/encoder (§4.4.3)
- `data_uri.blood`, `resource.blood` — RFC 2397 `data:` URIs & `service ResourceLoader`
- `parse/{parse,sections,validate}.blood` — strict JSON parser & single authoritative validator
- `accessor.blood` — unified single- & multi-buffer typed readers (`scalar`, `vec2/3/4`, `mat2/3/4`, `joints`, `indices`, `sparse`, normalized ints)
- `scene.blood`, `animate.blood`, `geometry.blood` — `world_matrices`, `skin_matrices`, `mesh_bounds`, animation sampling, smooth normals, `transform_aabb`
- `encode.blood` — validated lossless JSON/GLB serializer

## License

MIT
