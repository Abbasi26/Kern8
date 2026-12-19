#include "k8_live.h"
#include <limits.h>

static unsigned shared(const k8_job *a, const k8_job *b) {
    unsigned n=0;
    if (a) while (n<a->length && n+1<b->length && a->tokens[n]==b->tokens[n]) ++n;
    return n;
}
static unsigned smooth(unsigned old, unsigned n, unsigned weight) {
    return (unsigned)(((uint64_t)old*(weight-1)+n+weight/2)/weight);
}
static unsigned rate(unsigned n, unsigned ms) {
    uint64_t v=(uint64_t)n*1000/ms;
    return v>10000000 ? 10000000 : v ? (unsigned)v : 1;
}
void k8_observe(k8_profile *p, unsigned length, unsigned prefix, const k8_usage *u) {
    if (!p || !u || prefix>length || length>K8_TOKENS) return;
    if (u->fresh>=0 && (unsigned)u->fresh<=length) {
        if (prefix>=32) {
            unsigned saved=length-(unsigned)u->fresh;
            unsigned pct=saved>=prefix ? 100 : 100*saved/prefix;
            p->reuse_pct=smooth(p->reuse_pct,pct,2);
        }
        if (u->fresh>=8 && u->prefill_ms>=2)
            p->prefill_tps=smooth(p->prefill_tps,rate((unsigned)u->fresh,u->prefill_ms),4);
    } else if (prefix>=32) {
        p->reuse_pct/=2;
    }
    if (u->predicted>=4 && u->decode_ms>=2)
        p->decode_tps=smooth(p->decode_tps,rate(u->predicted,u->decode_ms),4);
}

static uint64_t deadline(const k8_job *j) {
    return j->due_ms ? j->due_ms : UINT64_MAX;
}

int k8_choose(const k8_pending *jobs, unsigned count, const k8_job *prev,
              const k8_profile *p, unsigned context, unsigned max_wait,
              int policy, k8_choice *out) {
    if (!jobs || !count || count>K8_PENDING || !p || !out ||
        !p->prefill_tps || !p->decode_tps || p->reuse_pct>100 ||
        policy<K8_FIFO || policy>K8_EDF_PREFIX || !context || context>K8_TOKENS ||
        (prev && (!prev->tokens || !prev->length || prev->length>context))) return K8_ARGUMENT;
    unsigned match[K8_PENDING], oldest=0;
    for (unsigned i=0;i<count;++i) {
        const k8_job *j=&jobs[i].job;
        if (!j->tokens || !j->length || !j->output || !j->weight || j->weight>1000)
            return K8_ARGUMENT;
        if ((uint64_t)j->length+j->output>=context) return K8_CONTEXT;
        if (jobs[i].age_ms>jobs[oldest].age_ms) oldest=i;
        match[i]=shared(prev,j);
    }
    out->forced=max_wait && jobs[oldest].age_ms>=max_wait;
    out->window=1;
    unsigned pick=0;
    if (out->forced) pick=oldest;
    else if (policy==K8_EDF_PREFIX || policy==K8_PREFIX) {
        for (unsigned i=1;i<count;++i) {
            uint64_t a=policy==K8_PREFIX ? 0 : deadline(&jobs[i].job);
            uint64_t b=policy==K8_PREFIX ? 0 : deadline(&jobs[pick].job);
            if (a<b || (a==b && match[i]*p->reuse_pct/100>match[pick]*p->reuse_pct/100))
                pick=i;
        }
    } else if (policy!=K8_FIFO) {
        /* Fill eight places by cycling urgency, weight, affinity and age.
           Keep one place for the previous prompt if the slot is warm. */
        unsigned chosen[K8_MAX]={0}, n=count<8 ? count : 8;
        uint64_t selected=0;
        for (unsigned k=0;k<n;++k) {
            unsigned best=count;
            for (unsigned i=0;i<count;++i) {
                if (selected & (UINT64_C(1)<<i)) continue;
                if (best==count) {best=i; continue;}
                const k8_job *a=&jobs[i].job,*b=&jobs[best].job;
                int take=0;
                switch (k%4) {
                    case 0: take=deadline(a)<deadline(b); break;
                    case 1: take=a->weight>b->weight; break;
                    case 2: take=match[i]>match[best]; break;
                    default: take=jobs[i].age_ms>jobs[best].age_ms;
                }
                if (take) best=i;
            }
            selected|=UINT64_C(1)<<best;
        }
        k8_batch b={0};
        b.context=context;
        b.prefill_tps=p->prefill_tps;
        b.decode_tps=p->decode_tps;
        b.overhead_ms=p->overhead_ms;
        b.reuse_pct=p->reuse_pct;
        for (unsigned i=0;i<count;++i) if (selected & (UINT64_C(1)<<i)) {
            chosen[b.count]=i;
            b.job[b.count++]=jobs[i].job;
        }
        unsigned done=0,last=K8_COLD;
        if (prev) {
            if (prev->length+1>=context) return K8_CONTEXT;
            last=b.count++;
            b.job[last]=*prev;
            b.job[last].output=1;
            b.job[last].weight=1;
            done=1u<<last;
        }
        k8_result_queue r;
        if (k8_schedule(&b,done,last,0,policy,&r) || !r.count) return K8_ARGUMENT;
        pick=chosen[r.order[0]];
        out->window=n;
    }
    out->index=pick;
    out->prefix=match[pick];
    return 0;
}
