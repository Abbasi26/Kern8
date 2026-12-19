#ifndef K8_QUEUE_H
#define K8_QUEUE_H
#include <stdint.h>
#define K8_MAX 9
#define K8_COLD K8_MAX
typedef struct {
    const int *tokens; /* borrowed, already formatted for a single model */
    uint32_t length, output, due_ms, weight;
} k8_job;
typedef struct {
    uint32_t count, context, prefill_tps, decode_tps, overhead_ms, reuse_pct;
    k8_job job[K8_MAX];
} k8_batch;
typedef struct {
    uint32_t order[K8_MAX], count, on_time, points, prefill, reused;
    /* permutations counts orders covered, including dominated subtrees. */
    uint64_t finish_ms, weighted_ms, permutations;
    uint64_t cold_ms;
    uint32_t cold_points, cold_on_time;
} k8_result_queue;
enum { K8_FIFO, K8_PREFIX, K8_OPT, K8_ROBUST, K8_EDF_PREFIX };
/* All jobs must fit. due_ms=0 is background work without a deadline.
   done is a bit set, last is K8_COLD or a completed job.
   Return 0 on success, -1 for invalid input, 1-based index for overflow. */
int k8_schedule(const k8_batch *b, uint32_t done, unsigned last,
                uint64_t elapsed_ms, int policy, k8_result_queue *out);
#endif
