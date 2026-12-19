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
typedef struct {
    uint32_t size, context, threads, gpu_layers, kv, kv_mib, draft;
} k8n_config;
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
