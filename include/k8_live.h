#ifndef K8_LIVE_H
#define K8_LIVE_H
#include <stddef.h>
#include "k8_queue.h"

#ifdef __cplusplus
extern "C" {
#endif
/* ABI 1. Call k8_live_init once before starting workers. Call shutdown
   once after all workers join. All request storage is owned by the caller.
   UTF-8 callbacks are synchronous. A nonzero callback result cancels. */
enum { K8_OK=0, K8_ARGUMENT, K8_TRANSPORT, K8_PROTOCOL, K8_CANCELLED,
       K8_CONTEXT, K8_TIMED_OUT, K8_MEMORY };
enum { K8_EOS=1, K8_WORD, K8_LIMIT };
#define K8_TOKENS 32768
#define K8_PENDING 64
typedef int (*k8_poll_fn)(void *user);
typedef int (*k8_emit_fn)(void *user, const char *part, size_t bytes);
typedef struct {
    unsigned port, timeout_ms;
    k8_poll_fn poll;
    void *user;
} k8_endpoint;
typedef struct {
    unsigned context, slots;
} k8_props;
typedef struct {
    int fresh; /* -1 when not measured */
    unsigned predicted, stop, prefill_ms, decode_ms;
} k8_usage;
typedef struct {
    unsigned prefill_tps, decode_tps, overhead_ms, reuse_pct;
} k8_profile;
typedef struct {
    k8_job job; /* due_ms is the remaining time. Zero means no deadline. */
    unsigned age_ms;
} k8_pending;
typedef struct {
    unsigned index, prefix, window, forced;
} k8_choice;

unsigned k8_live_abi(void);
int k8_live_init(void);
void k8_live_shutdown(void);
int k8_properties(const k8_endpoint *ep, k8_props *props);
/* messages is a JSON array of {role,content} chat objects. out has
   capacity int elements. Special tokens depend on the chat template. */
int k8_prepare(const k8_endpoint *ep, const char *messages, int *out,
               unsigned capacity, unsigned *length);
int k8_generate(const k8_endpoint *ep, const k8_job *job, unsigned slot,
                unsigned temperature_milli, unsigned seed,
                k8_emit_fn emit, k8_usage *usage);
/* One dispatch decision for one idle slot. Candidates are in arrival order.
   previous is NULL or the last completed prompt on this slot. */
int k8_choose(const k8_pending *jobs, unsigned count, const k8_job *previous,
              const k8_profile *profile, unsigned context, unsigned max_wait_ms,
              int policy, k8_choice *result);
void k8_observe(k8_profile *profile, unsigned length, unsigned prefix,
                const k8_usage *usage);
#ifdef __cplusplus
}
#endif
#endif
