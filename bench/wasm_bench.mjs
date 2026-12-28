import fs from "node:fs";
import { performance } from "node:perf_hooks";

const [wasmPath, glbPath, warmupStr, itersStr] = process.argv.slice(2);
const warmup = Number(warmupStr);
const iters = Number(itersStr);
const glb = fs.readFileSync(glbPath);

const wasmBytes = fs.readFileSync(wasmPath);
const mod = new WebAssembly.Module(wasmBytes);
const imports = WebAssembly.Module.imports(mod);
if (imports.length !== 0) {
  throw new Error(`expected 0 imports, got ${imports.length}`);
}
const instance = new WebAssembly.Instance(mod, {});
const ex = instance.exports;
const ptr = ex.blood_alloc(glb.length, 16) >>> 0;
if (!ptr) throw new Error("blood_alloc failed");
new Uint8Array(ex.memory.buffer, ptr, glb.length).set(glb);

let digest = 0n;
for (let i = 0; i < warmup; i++) {
  digest = ex.wasm_parse_validate_glb(ptr, glb.length);
  if (digest === 0xffffffffffffffffn) throw new Error("wasm parse failed");
}
const times = [];
for (let i = 0; i < iters; i++) {
  const t0 = performance.now();
  digest = ex.wasm_parse_validate_glb(ptr, glb.length);
  const t1 = performance.now();
  if (digest === 0xffffffffffffffffn) throw new Error("wasm parse failed");
  times.push(t1 - t0);
}
ex.blood_free(ptr, glb.length);
times.sort((a, b) => a - b);
const med = times[Math.floor(times.length / 2)];
const p95 = times[Math.floor((times.length - 1) * 0.95)];
const mb_s = (glb.length / (1024 * 1024)) / (med / 1000);
console.log(JSON.stringify({
  median_ms: med,
  p95_ms: p95,
  throughput_mb_s: mb_s,
  in_bytes: glb.length,
  digest: Number(digest),
}));
