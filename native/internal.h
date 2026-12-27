#ifndef K8N_INTERNAL_H
#define K8N_INTERNAL_H
#include "k8_engine.h"
#include <stddef.h>
#define K8N_CHUNK 256u
#define K8N_LOOKAHEAD 8u
struct k8n_engine {
    k8n_config cfg;
    k8n_info info;
    int32_t *history;
    uint32_t filled, prefill_chunk;
    void *state;
    /* Internal only, preserving public ABI 1. */
    k8n_limits limits;
    k8n_memory memory;
    unsigned plan_only, limited;
};
int engine_start(k8n_engine *e, const char *file);
void engine_stop(k8n_engine *e);
int engine_tokens(k8n_engine *e, const char *s, int chat, int32_t *ids, uint32_t cap, uint32_t *n);
int engine_step(k8n_engine *e, unsigned pos, const int32_t *ids, unsigned n, int32_t *predictions);
int engine_rewind(k8n_engine *e, unsigned pos);
/* An optional exact prompt boundary for backends with a short rewind window.
   The restore result must never exceed the number of matching token IDs. */
void engine_save_prompt(k8n_engine *e, unsigned pos, unsigned limit);
unsigned engine_restore_prompt(k8n_engine *e, unsigned matched);
int engine_end(k8n_engine *e, int32_t token);
int engine_emit(k8n_engine *e, int32_t token, k8n_emit emit, void *user);
int choose_cache(k8n_engine *e, uint64_t entries, unsigned width, unsigned full_bytes);
uint64_t k8n_clock(void);
unsigned k8n_guess(const int32_t *h, unsigned n, unsigned cap, int32_t *out);
#endif
