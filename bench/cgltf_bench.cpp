#define CGLTF_IMPLEMENTATION
#include "cgltf.h"

#include <algorithm>
#include <chrono>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <vector>

static std::vector<unsigned char> read_file(const char* path) {
    FILE* f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "cannot open %s\n", path); exit(2); }
    if (fseek(f, 0, SEEK_END) != 0) { fprintf(stderr, "fseek failed %s\n", path); fclose(f); exit(2); }
    long sz = ftell(f);
    if (sz < 0) { fprintf(stderr, "ftell failed %s\n", path); fclose(f); exit(2); }
    if (fseek(f, 0, SEEK_SET) != 0) { fprintf(stderr, "fseek failed %s\n", path); fclose(f); exit(2); }
    std::vector<unsigned char> buf((size_t)sz);
    if (sz > 0 && fread(buf.data(), 1, (size_t)sz, f) != (size_t)sz) {
        fprintf(stderr, "short read %s\n", path); fclose(f); exit(2);
    }
    fclose(f);
    return buf;
}

static double percentile(std::vector<double>& v, double p) {
    std::sort(v.begin(), v.end());
    if (v.empty()) return 0.0;
    size_t idx = (p == 0.50) ? (v.size() / 2) : (size_t)(p * (double)(v.size() - 1));
    return v[idx];
}

int main(int argc, char** argv) {
    if (argc != 4) {
        fprintf(stderr, "usage: cgltf_bench <file.glb> <warmup> <iters>\n");
        return 2;
    }
    const char* path = argv[1];
    char* endw = nullptr;
    char* endi = nullptr;
    long warmup_l = strtol(argv[2], &endw, 10);
    long iters_l = strtol(argv[3], &endi, 10);
    if (!endw || *endw != '\0' || !endi || *endi != '\0' || warmup_l < 0 || iters_l < 1 || iters_l > 1000000) {
        fprintf(stderr, "invalid warmup/iters\n");
        return 2;
    }
    int warmup = (int)warmup_l;
    int iters = (int)iters_l;
    std::vector<unsigned char> bytes = read_file(path);

    auto run_once = [&](uint64_t& digest) -> int {
        cgltf_options opts = {};
        cgltf_data* data = nullptr;
        cgltf_result res = cgltf_parse(&opts, bytes.data(), bytes.size(), &data);
        if (res != cgltf_result_success) return 1;
        res = cgltf_validate(data);
        if (res != cgltf_result_success) {
            cgltf_free(data);
            return 2;
        }
        digest = (uint64_t)data->nodes_count
            ^ ((uint64_t)data->meshes_count << 12)
            ^ ((uint64_t)data->accessors_count << 24)
            ^ ((uint64_t)data->materials_count << 36);
        cgltf_free(data);
        return 0;
    };

    uint64_t digest = 0;
    for (int i = 0; i < warmup; ++i) {
        if (run_once(digest) != 0) return 1;
    }
    std::vector<double> times_ms;
    times_ms.reserve(iters);
    for (int i = 0; i < iters; ++i) {
        auto t0 = std::chrono::steady_clock::now();
        int rc = run_once(digest);
        auto t1 = std::chrono::steady_clock::now();
        if (rc != 0) return 1;
        times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());
    }
    struct rusage ru;
    getrusage(RUSAGE_SELF, &ru);
    double med = percentile(times_ms, 0.50);
    double p95 = percentile(times_ms, 0.95);
    double mb_s = ((double)bytes.size() / (1024.0 * 1024.0)) / (med / 1000.0);
    printf("{\"median_ms\":%.4f,\"p95_ms\":%.4f,\"throughput_mb_s\":%.2f,\"peak_rss_kb\":%ld,\"in_bytes\":%zu,\"digest\":%llu}\n",
        med, p95, mb_s, ru.ru_maxrss, bytes.size(), (unsigned long long)digest);
    return 0;
}
