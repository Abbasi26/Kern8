#include "k8_plan.h"
#include <stddef.h>

k8_status k8_plan(const k8_input *in, k8_result *out) {
    static const uint32_t buckets[] = {2048,4096,8192,16384,32768};
    const k8_result empty = {0};
    if (!out) return K8_INVALID;
    *out = empty;
    if (!in || !in->weights || !in->output_tokens) return K8_INVALID;
    const uint64_t tokens = (uint64_t)in->prompt_tokens + in->output_tokens + 1u; /* same guard as k8_schedule */
    const uint64_t fixed = (uint64_t)in->weights + in->scratch + in->margin;
    for (size_t i = 0; i < sizeof buckets / sizeof buckets[0]; ++i) {
        const uint32_t ctx = buckets[i];
        /* 2 (K,V) * 36 layers * 8 heads * 128 dims * 2 bytes = 144 KiB. */
        const uint32_t kv = ctx * 144u / 1024u;
        if (fixed + kv <= in->available) out->max_context = ctx;
        if (!out->context && ctx >= tokens) {
            out->context = ctx;
            out->kv_mib = kv;
            out->required_mib = fixed + kv;
            out->spare_mib = (int64_t)in->available - (int64_t)out->required_mib;
        }
    }
    if (!out->context) return K8_CONTEXT_LIMIT;
    if (out->spare_mib >= 0) return K8_CANDIDATE;
    const uint32_t aligned = ((uint32_t)tokens + 255u) / 256u * 256u;
    const uint64_t alt = fixed + aligned * 144u / 1024u;
    if (alt <= in->available) {
        out->alternate_context = aligned;
        out->alternate_spare_mib = (int64_t)in->available - (int64_t)alt;
    }
    return K8_NO_ROOM;
}
