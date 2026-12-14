#ifndef K8_RUNTIME_H
#define K8_RUNTIME_H
/* Proposal only. No inference implementation. C ABI, x86-64, cdecl.
   Strings: UTF-8. Borrowed input data valid through run(). Callback chunks
   are borrowed for one call and may split a Unicode code point. */
#include <stdint.h>
#define K8_ABI_VERSION 1u
typedef struct k8_engine k8_engine;
typedef struct {
    uint32_t size, abi_version;
    const char *model_path;
    uint32_t reserve_mib;
} k8_config;
typedef struct {
    uint32_t size, max_new_tokens;
    uint64_t request_id;
    const char *prompt;
    uint64_t length;
} k8_request;
typedef struct {
    uint32_t size, context, prompt_tokens, generated_tokens;
    uint64_t first_token_us, total_us, peak_device_bytes;
} k8_stats;
typedef int32_t (*k8_chunk)(void *user, const uint8_t *data, uint32_t length);
/* rc 0 success, 1 busy, 2 context limit, 3 budget, 4 cancelled,
   5 backend failure, 6 bad argument/version, 7 unknown request.
   One synchronous run per engine. Nonzero callback return cancels.
   Only cancel may run concurrently. Close only after run returns. */
int32_t k8_open(const k8_config *config, k8_engine **out);
int32_t k8_run(k8_engine *engine, const k8_request *request,
               k8_chunk emit, void *user, k8_stats *stats);
int32_t k8_cancel(k8_engine *engine, uint64_t request_id);
void k8_close(k8_engine *engine);
#endif
