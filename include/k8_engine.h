#ifndef K8_ENGINE_H
#define K8_ENGINE_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
/* ABI 1, x64, cdecl. Single owner: serialize calls, never reenter callbacks.
   k8native and k8lite implement this interface separately. */
typedef struct k8n_engine k8n_engine;
enum { K8N_OK, K8N_INVALID, K8N_MODEL, K8N_CONTEXT, K8N_BACKEND, K8N_CANCELLED, K8N_BUDGET };
/* Lite Q4 keeps an exact window. Q4_RAW is the legacy Lite-only layout. */
enum { K8N_AUTO, K8N_FULL, K8N_Q8, K8N_Q4, K8N_Q4_RAW };
/* Select maximum fitting GPU suffix in the additive Lite planning API. */
#define K8N_GPU_LAYERS_AUTO UINT32_MAX
typedef struct {
    uint32_t size, context, threads, gpu_layers, kv, kv_mib, draft;
} k8n_config;
/* Additive Lite planning API; existing ABI-1 structs and functions are unchanged.
   Zero byte limits mean no explicit cap. Host estimate covers engine-owned
   payloads and the full mapped file, not whole-process RSS/driver overhead. */
typedef struct {
    uint32_t size;
    uint64_t ram_bytes, vram_bytes;
} k8n_limits;
enum { K8N_GPU_NOT_REQUESTED, K8N_GPU_NOT_BUILT, K8N_GPU_UNAVAILABLE, K8N_GPU_AVAILABLE };
typedef struct {
    uint32_t size, context, kv, threads, gpu_layers, gpu_status, gpu_major, gpu_minor;
    uint64_t model_bytes, kv_bytes, host_aux_bytes, tokenizer_peak_bytes, host_required_bytes;
    uint64_t gpu_weight_bytes, gpu_scratch_bytes, gpu_required_bytes, gpu_free_bytes;
} k8n_memory;
/* Inspect validates metadata/tokenizer and does not allocate the KV cache or
   upload weights. Return code controls admission; report can be populated
   even when admission fails. Set size on all supplied structs.
   Limited Lite tokenization cannot return more tokens than effective context.
   The libllama implementation returns K8N_BACKEND for these two extensions. */
int k8n_plan(const char *model, const k8n_config *config, const k8n_limits *limits,
             k8n_memory *report);
int k8n_open_limited(const char *model, const k8n_config *config, const k8n_limits *limits,
                     k8n_memory *report, k8n_engine **out);
typedef struct {
    uint32_t size, prompt, reused, generated, proposed, accepted, passes, eos;
    uint64_t first_us, total_us;
} k8n_stats;
typedef struct {
    uint32_t context, kv, vocab;
    uint64_t kv_bytes;
    const char *backend;
} k8n_info;
/* Return nonzero to stop. Text is borrowed and may split UTF-8 characters. */
typedef int (*k8n_emit)(void *, int32_t token, const char *text, uint32_t size);
typedef int (*k8n_poll)(void *);
uint32_t k8n_abi(void);
int k8n_open(const char *model, const k8n_config *config, k8n_engine **out);
int k8n_describe(k8n_engine *engine, k8n_info *out);
/* chat=0 plain UTF-8, 1 user turn with model template, 2 explicit ChatML. */
int k8n_tokenize(k8n_engine *engine, const char *text, int chat, int32_t *ids,
                 uint32_t capacity, uint32_t *count);
int k8n_generate(k8n_engine *engine, const int32_t *ids, uint32_t length,
                 uint32_t limit, k8n_emit emit, k8n_poll poll, void *user, k8n_stats *stats);
void k8n_reset(k8n_engine *engine);
void k8n_close(k8n_engine *engine);
#ifdef __cplusplus
}
#endif
#endif
