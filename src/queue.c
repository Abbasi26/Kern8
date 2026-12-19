#include "k8_queue.h"
#include <stddef.h>
#include <stdlib.h>

typedef struct {
    uint64_t finish, weighted;
    uint32_t points, on, cold_points, cold_on;
} prefix;

typedef struct {
    const k8_batch *b;
    int policy;
    uint32_t fresh[K8_MAX+1][K8_MAX];
    uint64_t cost[K8_MAX+1][K8_MAX];
    k8_result_queue best;
    uint64_t trials;
    prefix *memo;
} search;

static uint64_t duration(uint32_t n, uint32_t rate) {
    return (1000ULL*n+rate-1)/rate;
}

static uint32_t common(const k8_job *a, const k8_job *b) {
    uint32_t i=0;
    /* Re-evaluate the last prompt token even on an exact match. */
    while (i<a->length && i+1<b->length && a->tokens[i]==b->tokens[i]) ++i;
    return i;
}

static int better(int policy, const k8_result_queue *a, const k8_result_queue *b) {
    if (policy==K8_ROBUST) {
        if (a->cold_points!=b->cold_points) return a->cold_points>b->cold_points;
        if (a->cold_on_time!=b->cold_on_time) return a->cold_on_time>b->cold_on_time;
    }
    if (a->points!=b->points) return a->points>b->points;
    if (a->on_time!=b->on_time) return a->on_time>b->on_time;
    if (a->finish_ms!=b->finish_ms) return a->finish_ms<b->finish_ms;
    return a->weighted_ms<b->weighted_ms;
}

/* A previous prefix can dominate this one only with the same remaining
   jobs and last job. For that pair, every suffix has identical step costs.
   Cold elapsed time depends only on the set, not the order. An earlier
   warm finish can only improve future deadline hits. Equal ranks retain
   the first DFS prefix. Eviction only costs work, never correctness. */
static int dominated(search *s, unsigned left, unsigned last,
                     const k8_result_queue *p) {
    if (!s->memo || p->count<2 || !(left & (left-1u))) return 0;
    prefix *m=&s->memo[(size_t)left*s->b->count+last];
    if (m->finish && m->finish<=p->finish_ms) {
        if (s->policy==K8_ROBUST) {
            if (m->cold_points!=p->cold_points) {
                if (m->cold_points>p->cold_points) return 1;
                goto remember;
            }
            if (m->cold_on!=p->cold_on_time) {
                if (m->cold_on>p->cold_on_time) return 1;
                goto remember;
            }
        }
        if (m->points!=p->points) {
            if (m->points>p->points) return 1;
        } else if (m->on!=p->on_time) {
            if (m->on>p->on_time) return 1;
        } else if (m->finish<p->finish_ms || m->weighted<=p->weighted_ms) {
            return 1;
        }
    }
remember:
    m->finish=p->finish_ms;
    m->weighted=p->weighted_ms;
    m->points=p->points;
    m->on=p->on_time;
    m->cold_points=p->cold_points;
    m->cold_on=p->cold_on_time;
    return 0;
}

static void visit(search *s, unsigned left, unsigned last, k8_result_queue path) {
    if (!left) {
        if (!s->trials || better(s->policy,&path,&s->best)) s->best=path;
        ++s->trials;
        return;
    }
    if (dominated(s,left,last,&path)) {
        uint64_t covered=1;
        unsigned n=0;
        for (unsigned bits=left;bits;bits&=bits-1u) covered*=++n;
        s->trials+=covered;
        return;
    }
    const k8_batch *b=s->b;
    unsigned pick=K8_MAX;
    if (s->policy==K8_PREFIX || s->policy==K8_EDF_PREFIX) {
        uint64_t earliest=UINT64_MAX;
        unsigned saved=0;
        for (unsigned i=0;i<b->count;++i) if (left&(1u<<i)) {
            unsigned gain=b->job[i].length-s->fresh[last][i];
            uint64_t due=(s->policy==K8_EDF_PREFIX && b->job[i].due_ms)
                         ? b->job[i].due_ms : UINT64_MAX;
            if (pick==K8_MAX || due<earliest || (due==earliest && gain>saved)) {
                pick=i;
                saved=gain;
                earliest=due;
            }
        }
    }
    for (unsigned i=0;i<b->count;++i) if (left&(1u<<i)) {
        if (pick!=K8_MAX && pick!=i) continue;
        const k8_job *j=&b->job[i];
        k8_result_queue next=path;
        next.order[next.count++]=i;
        next.prefill+=s->fresh[last][i];
        next.reused+=j->length-s->fresh[last][i];
        next.finish_ms+=s->cost[last][i];
        next.cold_ms+=s->cost[K8_COLD][i];
        if (j->due_ms && next.cold_ms<=j->due_ms) {
            next.cold_points+=j->weight;
            ++next.cold_on_time;
        }
        next.weighted_ms+=next.finish_ms*j->weight;
        if (j->due_ms && next.finish_ms<=j->due_ms) {
            next.points+=j->weight;
            ++next.on_time;
        }
        visit(s,left^(1u<<i),i,next);
        if (s->policy==K8_FIFO) break;
    }
}

int k8_schedule(const k8_batch *b, uint32_t done, unsigned last,
                uint64_t elapsed_ms, int policy, k8_result_queue *out) {
    if (!out) return -1;
    const k8_result_queue empty={0};
    *out=empty;
    if (!b || b->count<1 || b->count>K8_MAX || !b->context ||
        b->context>1048576 || !b->prefill_tps || !b->decode_tps ||
        b->reuse_pct>100 || elapsed_ms>UINT32_MAX || done>>b->count ||
        (last!=K8_COLD && (last>=b->count || !(done&(1u<<last)))) ||
        policy<K8_FIFO || policy>K8_EDF_PREFIX) return -1;
    search s={0};
    s.b=b;
    s.policy=policy;
    for (unsigned i=0;i<b->count;++i) {
        const k8_job *j=&b->job[i];
        if (!j->tokens || !j->length || !j->output || !j->weight || j->weight>1000) return -1;
        if ((uint64_t)j->length+j->output>=b->context) return (int)i+1;
    }
    for (unsigned i=0;i<=K8_MAX;++i) {
        if (i>=b->count && i!=K8_COLD) continue;
        for (unsigned k=0;k<b->count;++k) {
            const k8_job *j=&b->job[k];
            uint32_t same=i==K8_COLD ? 0 : common(&b->job[i],j);
            s.fresh[i][k]=j->length-same*b->reuse_pct/100;
            s.cost[i][k]=duration(s.fresh[i][k],b->prefill_tps)
                         +duration(j->output,b->decode_tps)+b->overhead_ms;
        }
    }
    k8_result_queue start={0};
    start.finish_ms=start.cold_ms=elapsed_ms;
    unsigned left=((1u<<b->count)-1)^done;
    unsigned remaining=0;
    for (unsigned bits=left;bits;bits&=bits-1u) ++remaining;
    /* At most 144 KiB for 9 jobs. Fall back to the full DFS on OOM. */
    if ((policy==K8_OPT || policy==K8_ROBUST) && remaining>=6)
        s.memo=calloc((size_t)(1u<<b->count)*b->count,sizeof *s.memo);
    visit(&s,left,last,start);
    free(s.memo);
    *out=s.best;
    out->permutations=s.trials;
    return 0;
}
