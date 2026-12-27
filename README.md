# gltf

Pure-Blood **glTF 2.0 / GLB** parser, structural validator, typed accessor reader, `data:` URI resolver, scene transform evaluator, and GLB encoder (`namespace gltf`, `caps: []`, zero FFI, zero `unsafe`).

Tested against **24 official Khronos `glTF-Sample-Assets`** models (17 `.glb` + 7 embedded `.gltf` up to 4 buffers), including `Box.glb`, `BoxInterleaved.glb`, `BoxTextured.glb`, `BoxVertexColors.glb`, `BoxAnimated.glb`, `AnimatedMorphCube.glb`, `Duck.glb`, `RiggedSimple.glb`, `CesiumMilkTruck.glb`, `CesiumMan.glb`, `InterpolationTest.glb`, `VertexColorTest.glb`, `MultiUVTest.glb`, `NegativeScaleTest.glb`, `OrientationTest.glb`, `TextureCoordinateTest.glb`, `AlphaBlendModeTest.glb` (2.9 MB), `Triangle.gltf`, `TriangleWithoutIndices.gltf`, `Cameras.gltf`, `AnimatedTriangle.gltf`, `SimpleMorph.gltf`, `SimpleSkin.gltf`, and `SimpleSparseAccessor.gltf`.

Works on Linux, macOS, Windows, and WebAssembly (`wasm32-wasip1 --opt z` verified at **256 KB raw / 90 KB gzip** including `parse`, `world_matrices`, and `encode_document`).

## Install

```sh
blood pkg add github:<your-user>/blood-gltf@v0.3.0
```

## Quick start

```blood
let limits = gltf.Limits.default()
let (doc, bin) = gltf.parse_glb_document(glb_bytes, limits)?
let positions = gltf.accessor_vec3(doc, bin.view_of(), 0, limits)?
let indices = gltf.accessor_indices(doc, bin.view_of(), 1, limits)?
let worlds = gltf.world_matrices(doc)?
```

### Multi-buffer `.gltf` (embedded `data:` URIs)

```blood
let doc = gltf.parse(json_bytes, limits)?
let buffers = gltf.resolve_all_buffers(doc, [], limits)?
let times = gltf.accessor_scalar_f32_in(doc, buffers.view_of(), 2, limits)?
let rotations = gltf.accessor_vec4_in(doc, buffers.view_of(), 3, limits)?
```

### Extract embedded textures / images

```blood
let (mime, png_bytes) = gltf.resolve_image(doc, bin.view_of(), 0, limits)?
```

### Encode GLB 2.0

```blood
let glb_bytes = gltf.encode_glb(json_bytes, bin_bytes, limits)?
```

## Capabilities & Architecture

- **Library `caps: []`** — zero filesystem, network, clock, or FFI access (only `test_caps: [.Fs]` for reading Khronos fixtures in tests).
- **Reuses Blood stdlib** — `std.json.Cursor`, `std.bytes.Reader`, `std.bytes.Bytes`, `std.enc.base64_decode_vec`, `std.f32.from_bits`.
- **Naming compliance** — `blood-lint.json` enables `{"lexicon": true}`.
- **Full glTF 2.0 core sections**:
  - `asset` (2.x), `scenes`, `nodes` (TRS + `matrix` conflict check + iterative cycle detection), `meshes`, `primitives`, `accessors` (including `sparse` and zero-initialized missing `bufferView`), `bufferViews` (`byteStride` spec validation), `buffers`, `materials` (full PBR + normal/occlusion/emissive textures + `alphaMode` + `doubleSided`), `samplers`, `images`, `textures`, `cameras` (perspective/orthographic), `skins`, `animations`, `extensionsUsed`, `extensionsRequired`.
- **Safety invariants**:
  - Overflow-checked offset/length/stride arithmetic (`checked_add`, `checked_mul`).
  - Non-finite float rejection (`NaN`, `Infinity`).
  - Configurable `Limits` (file, JSON, BIN, item count, index count).
  - Exact GLB 4-byte chunk alignment (`0x20` JSON padding, `0x00` BIN padding) and trailing-byte rejection.

## Verification

```sh
blood test
blood test -k "property" --seeds 200
blood check
blood lint
```

## Roadmap

- Preserve per-object `extensions` / `extras` payloads on round-trip encoding.
- `MAT2` / `MAT3` accessor reader helpers and single-buffer `validate_mesh_indices` shortcut.
- Animation curve sampling helpers (`LINEAR`, `STEP`, `CUBICSPLINE`).
- Optional `data:` URI encoding helper for exporting self-contained `.gltf` files.

## License

MIT
