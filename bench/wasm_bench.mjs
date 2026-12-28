import fs from "node:fs";
import { performance } from "node:perf_hooks";

const args = process.argv.slice(2);
if (args.length !== 4) {
  throw new Error("usage: wasm_bench.mjs <wasm> <file.glb> <warmup> <iters>");
}
const [wasmPath, glbPath, warmupStr, itersStr] = args;
const warmup = Number(warmupStr);
const iters = Number(itersStr);
if (!Number.isInteger(warmup) || warmup < 0 || !Number.isInteger(iters) || iters < 1) {
  throw new Error(`invalid warmup/iters: ${warmupStr}/${itersStr}`);
}
const glb = fs.readFileSync(glbPath);

const wasmBytes = fs.readFileSync(wasmPath);
const mod = new WebAssembly.Module(wasmBytes);
const imports = WebAssembly.Module.imports(mod);
if (imports.length !== 0) {
  throw new Error(`expected 0 imports, got ${imports.length}`);
}
const instance = new WebAssembly.Instance(mod, {});
const ex = instance.exports;
if (typeof ex.__wasm_call_ctors === "function") ex.__wasm_call_ctors();

const ptr = ex.blood_alloc(glb.length, 16) >>> 0;
if (!ptr) throw new Error("blood_alloc failed");
let digest = 0n;
const times = [];
try {
  new Uint8Array(ex.memory.buffer, ptr, glb.length).set(glb);
  for (let i = 0; i < warmup; i++) {
    digest = BigInt.asUintN(64, ex.wasm_parse_validate_glb(ptr, glb.length));
    if (digest === 0xffffffffffffffffn) throw new Error("wasm parse failed");
  }
  for (let i = 0; i < iters; i++) {
    const t0 = performance.now();
    digest = BigInt.asUintN(64, ex.wasm_parse_validate_glb(ptr, glb.length));
    const t1 = performance.now();
    if (digest === 0xffffffffffffffffn) throw new Error("wasm parse failed");
    times.push(t1 - t0);
  }
} finally {
  ex.blood_free(ptr, glb.length);
}
times.sort((a, b) => a - b);
const med = times[Math.floor(times.length / 2)];
const p95 = times[Math.floor((times.length - 1) * 0.95)];
const mb_s = med > 0 ? (glb.length / (1024 * 1024)) / (med / 1000) : 0;
console.log(JSON.stringify({
  median_ms: med,
  p95_ms: p95,
  throughput_mb_s: mb_s,
  in_bytes: glb.length,
  digest: digest.toString(),
}));
