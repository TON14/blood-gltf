use std::env;
use std::fs;
use std::time::Instant;

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() != 4 {
        eprintln!("usage: gltf_rust_bench <file.glb> <warmup> <iters>");
        std::process::exit(2);
    }
    let bytes = fs::read(&args[1]).expect("read glb");
    let warmup: usize = args[2].parse().expect("warmup");
    let iters: usize = args[3].parse().expect("iters");
    if iters == 0 {
        eprintln!("iters must be >= 1");
        std::process::exit(2);
    }

    let run_once = || -> u64 {
        let glb = gltf::Glb::from_slice(&bytes).expect("glb");
        let root = gltf::json::Root::from_slice(&glb.json).expect("json");
        let doc = gltf::Document::from_json(root).expect("validate");
        (doc.nodes().len() as u64)
            ^ ((doc.meshes().len() as u64) << 12)
            ^ ((doc.accessors().len() as u64) << 24)
            ^ ((doc.materials().len() as u64) << 36)
    };

    let mut digest = 0u64;
    for _ in 0..warmup {
        digest = run_once();
    }
    let mut times_ms = Vec::with_capacity(iters);
    for _ in 0..iters {
        let t0 = Instant::now();
        digest = std::hint::black_box(run_once());
        times_ms.push(t0.elapsed().as_secs_f64() * 1000.0);
    }
    times_ms.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let med = times_ms[times_ms.len() / 2];
    let p95 = times_ms[((times_ms.len() - 1) * 95) / 100];
    let mb_s = (bytes.len() as f64 / (1024.0 * 1024.0)) / (med / 1000.0);
    println!(
        "{{\"median_ms\":{:.4},\"p95_ms\":{:.4},\"throughput_mb_s\":{:.2},\"in_bytes\":{},\"digest\":{}}}",
        med, p95, mb_s, bytes.len(), digest
    );
}
