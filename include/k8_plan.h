#ifndef K8_PLAN_H
#define K8_PLAN_H
#include <stdint.h>
/* Cold start, one sequence. Target: original Qwen3 4B or 8B, FP16 KV.
   Adds one context token beyond prompt and output, like k8_schedule.
   All memory sizes are MiB. No device discovery or model loading. */
typedef struct {
    uint32_t available, weights, scratch, margin;
    uint32_t prompt_tokens, output_tokens;
} k8_input;

typedef struct {
    uint32_t context, kv_mib, max_context;
    uint64_t required_mib;
    int64_t spare_mib;
    /* Optional alternative when a standard bucket fails. Requires backend
       alignment and allocation checks before it may be used. */
    uint32_t alternate_context;
    int64_t alternate_spare_mib;
} k8_result;

typedef enum {
    K8_CANDIDATE = 0, K8_NO_ROOM = 1, K8_CONTEXT_LIMIT = 2, K8_INVALID = 3
} k8_status;

k8_status k8_plan(const k8_input *in, k8_result *out);
#endif
