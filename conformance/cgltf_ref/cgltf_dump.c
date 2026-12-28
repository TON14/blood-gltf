#define CGLTF_IMPLEMENTATION
#include "cgltf.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void print_json_f32(float v) {
    if (!isfinite(v)) {
        printf("null");
    } else {
        printf("%.9g", (double)v);
    }
}

static size_t type_num_components(cgltf_type t) {
    switch (t) {
        case cgltf_type_scalar: return 1;
        case cgltf_type_vec2: return 2;
        case cgltf_type_vec3: return 3;
        case cgltf_type_vec4: return 4;
        case cgltf_type_mat2: return 4;
        case cgltf_type_mat3: return 9;
        case cgltf_type_mat4: return 16;
        default: return 0;
    }
}

static const char* type_name(cgltf_type t) {
    switch (t) {
        case cgltf_type_scalar: return "SCALAR";
        case cgltf_type_vec2: return "VEC2";
        case cgltf_type_vec3: return "VEC3";
        case cgltf_type_vec4: return "VEC4";
        case cgltf_type_mat2: return "MAT2";
        case cgltf_type_mat3: return "MAT3";
        case cgltf_type_mat4: return "MAT4";
        default: return "INVALID";
    }
}

int main(int argc, char** argv) {
    if (argc != 2) {
        fprintf(stderr, "usage: cgltf_dump <file>\n");
        return 2;
    }
    const char* path = argv[1];
    cgltf_options opts;
    memset(&opts, 0, sizeof(opts));
    cgltf_data* data = NULL;
    cgltf_result res = cgltf_parse_file(&opts, path, &data);
    if (res != cgltf_result_success) {
        printf("{\"ok\":false,\"parse_res\":%d,\"validate_res\":-1}\n", (int)res);
        return 1;
    }
    cgltf_result val_res = cgltf_validate(data);
    cgltf_result buf_res = cgltf_load_buffers(&opts, data, path);
    if (buf_res != cgltf_result_success) {
        printf("{\"ok\":true,\"parse_res\":0,\"validate_res\":%d,\"buf_res\":%d,\"world_matrices\":[],\"accessors\":[]}\n",
               (int)val_res, (int)buf_res);
        cgltf_free(data);
        return 0;
    }

    printf("{\"ok\":true,\"parse_res\":0,\"validate_res\":%d,\"buf_res\":0,\"world_matrices\":[", (int)val_res);
    for (size_t i = 0; i < data->nodes_count; ++i) {
        if (i > 0) putchar(',');
        cgltf_float m[16];
        cgltf_node_transform_world(&data->nodes[i], m);
        putchar('[');
        for (int k = 0; k < 16; ++k) {
            if (k > 0) putchar(',');
            print_json_f32(m[k]);
        }
        putchar(']');
    }
    printf("],\"accessors\":[");
    for (size_t i = 0; i < data->accessors_count; ++i) {
        if (i > 0) putchar(',');
        const cgltf_accessor* acc = &data->accessors[i];
        size_t nc = type_num_components(acc->type);
        int is_meshopt = (acc->buffer_view && acc->buffer_view->has_meshopt_compression) ? 1 : 0;
        int has_bv = acc->buffer_view ? 1 : 0;
        printf("{\"idx\":%zu,\"type\":\"%s\",\"comp\":%d,\"norm\":%s,\"count\":%zu,\"meshopt\":%s,\"has_bv\":%s,\"sparse\":%s",
               i, type_name(acc->type), (int)acc->component_type,
               acc->normalized ? "true" : "false",
               acc->count, is_meshopt ? "true" : "false",
               has_bv ? "true" : "false",
               acc->is_sparse ? "true" : "false");
        if (is_meshopt || nc == 0 || acc->count == 0) {
            printf(",\"floats\":null,\"floats_ok\":true,\"uints\":null,\"uints_ok\":true}");
            continue;
        }
        /* Dump exact floats using cgltf_accessor_read_float */
        printf(",\"floats\":[");
        float tmp[16];
        int ok_f = 1;
        for (size_t k = 0; k < acc->count; ++k) {
            if (!cgltf_accessor_read_float(acc, k, tmp, nc)) {
                ok_f = 0;
                break;
            }
            if (k > 0) putchar(',');
            for (size_t c = 0; c < nc; ++c) {
                if (c > 0) putchar(',');
                print_json_f32(tmp[c]);
            }
        }
        printf("],\"floats_ok\":%s", ok_f ? "true" : "false");
        /* For scalar integer or VEC4 u8/u16, buffer uints first so failed reads never emit uninitialized bytes. */
        if ((acc->type == cgltf_type_scalar || acc->type == cgltf_type_vec4) &&
            !acc->normalized &&
            (acc->component_type == cgltf_component_type_r_8u ||
             acc->component_type == cgltf_component_type_r_16u ||
             acc->component_type == cgltf_component_type_r_32u)) {
            size_t total_u = acc->count * nc;
            cgltf_uint* ubuf = (cgltf_uint*)malloc(total_u * sizeof(cgltf_uint));
            int ok_u = (ubuf != NULL) ? 1 : 0;
            if (ubuf != NULL) {
                for (size_t k = 0; k < acc->count; ++k) {
                    if (!cgltf_accessor_read_uint(acc, k, ubuf + k * nc, nc)) {
                        ok_u = 0;
                        break;
                    }
                }
            }
            if (ok_u) {
                printf(",\"uints\":[");
                for (size_t j = 0; j < total_u; ++j) {
                    if (j > 0) putchar(',');
                    printf("%u", (unsigned)ubuf[j]);
                }
                printf("],\"uints_ok\":true");
            } else {
                printf(",\"uints\":null,\"uints_ok\":false");
            }
            free(ubuf);
        } else {
            printf(",\"uints\":null,\"uints_ok\":true");
        }
        putchar('}');
    }
    printf("]}\n");
    cgltf_free(data);
    return 0;
}
