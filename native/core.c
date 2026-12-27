#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include "internal.h"
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <time.h>
#endif

uint64_t k8n_clock(void) {
#ifdef _WIN32
    LARGE_INTEGER t,f;
    QueryPerformanceCounter(&t);
    QueryPerformanceFrequency(&f);
    return (uint64_t)(t.QuadPart/f.QuadPart)*1000000 +
           (uint64_t)(t.QuadPart%f.QuadPart)*1000000/(uint64_t)f.QuadPart;
#else
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return (uint64_t)t.tv_sec*1000000+(uint64_t)t.tv_nsec/1000;
#endif
}

uint32_t k8n_abi(void) { return 1; }

int choose_cache(k8n_engine *e, uint64_t entries, unsigned width, unsigned full_bytes) {
    if (!entries || entries>UINT64_MAX/40 || !width) return K8N_MODEL;
    uint64_t budget=e->cfg.kv_mib ? (uint64_t)e->cfg.kv_mib<<20 : UINT64_MAX;
    for (unsigned fmt=K8N_FULL; fmt<=K8N_Q4_RAW; ++fmt) {
        if (fmt==K8N_Q4_RAW && e->cfg.kv!=fmt) continue;
        if (e->cfg.kv && e->cfg.kv!=fmt) continue;
        if (fmt!=K8N_FULL && width%32) continue;
        uint64_t bytes=fmt==K8N_FULL ? entries*full_bytes : entries/32*(fmt==K8N_Q8 ? 34 : 18);
        if (bytes<=budget) {
            e->info.kv=fmt;
            e->info.kv_bytes=bytes;
            return 0;
        }
    }
    return K8N_BUDGET;
}

static int open_impl(const char *model,const k8n_config *cfg,const k8n_limits *limits,
                     k8n_memory *report,k8n_engine **out,unsigned plan_only,unsigned limited) {
    if (!out) return K8N_INVALID;
    *out=NULL;
    if (report) {
        if (report->size!=sizeof *report) return K8N_INVALID;
        memset(report,0,sizeof *report);
        report->size=sizeof *report;
    }
    if (!model || !*model || !cfg || cfg->size!=sizeof *cfg ||
        cfg->context<8 || cfg->context>131072 || cfg->threads>256 ||
        cfg->kv>K8N_Q4_RAW || cfg->draft>K8N_LOOKAHEAD || (cfg->gpu_layers>4096 && !(limited && cfg->gpu_layers==K8N_GPU_LAYERS_AUTO)) ||
        (limits && limits->size!=sizeof *limits))
        return K8N_INVALID;
    k8n_engine *e=calloc(1,sizeof *e);
    if (!e) return K8N_BACKEND;
    e->cfg=*cfg;
    if (limits) e->limits=*limits;
    e->memory.size=sizeof e->memory;
    e->plan_only=plan_only;
    e->limited=limited;
    e->prefill_chunk=K8N_CHUNK;
    e->info.context=cfg->context;
    int rc=engine_start(e,model);
    if (!rc && !plan_only) {
        e->history=calloc(e->info.context,sizeof *e->history);
        if (!e->history) rc=K8N_BACKEND;
    }
    if (report) *report=e->memory;
    if (rc || plan_only) { k8n_close(e); return rc; }
    *out=e;
    return 0;
}
int k8n_open(const char *model,const k8n_config *cfg,k8n_engine **out) {
    return open_impl(model,cfg,NULL,NULL,out,0,0);
}
int k8n_plan(const char *model,const k8n_config *cfg,const k8n_limits *limits,k8n_memory *report) {
    k8n_engine *unused=NULL;
    if (!report) return K8N_INVALID;
    return open_impl(model,cfg,limits,report,&unused,1,1);
}
int k8n_open_limited(const char *model,const k8n_config *cfg,const k8n_limits *limits,
                     k8n_memory *report,k8n_engine **out) {
    return open_impl(model,cfg,limits,report,out,0,1);
}

int k8n_describe(k8n_engine *e,k8n_info *out) {
    if (!e || !out) return K8N_INVALID;
    *out=e->info;
    return 0;
}

int k8n_tokenize(k8n_engine *e,const char *s,int chat,int32_t *ids,uint32_t cap,uint32_t *n) {
    if (!e || !s || !*s || strlen(s)>1048576 || chat<0 || chat>2 ||
        !ids || !n || !cap || cap>131072) return K8N_INVALID;
    *n=0;
    return engine_tokens(e,s,chat,ids,cap,n);
}

/* Find the longest recent suffix match. The model still verifies every token. */
unsigned k8n_guess(const int32_t *h,unsigned n,unsigned cap,int32_t *out) {
    if (!cap || n<3) return 0;
    unsigned floor=n>2048 ? n-2048 : 0;
    for (unsigned width=n<9 ? n-1 : 8; width>=2; --width) {
        for (unsigned end=n-1; end>=floor+width; --end) {
            if (h[end-1]==h[n-1] && !memcmp(h+end-width,h+n-width,width*sizeof *h)) {
                unsigned k=n-end<cap ? n-end : cap;
                memcpy(out,h+end,k*sizeof *h);
                return k;
            }
        }
    }
    return 0;
}

void k8n_reset(k8n_engine *e) {
    if (e) { engine_rewind(e,0); e->filled=0; }
}
void k8n_close(k8n_engine *e) {
    if (e) { engine_stop(e); free(e->history); free(e); }
}

int k8n_generate(k8n_engine *e,const int32_t *ids,uint32_t n,uint32_t limit,
                 k8n_emit emit,k8n_poll poll,void *user,k8n_stats *s) {
    if (!e || !ids || !emit || !n || !limit || !s || s->size!=sizeof *s) return K8N_INVALID;
    memset(s,0,sizeof *s);
    s->size=sizeof *s;
    if ((uint64_t)n+limit>e->info.context) return K8N_CONTEXT;
    for (unsigned i=0;i<n;++i) if ((uint32_t)ids[i]>=e->info.vocab) return K8N_INVALID;
    uint64_t start=k8n_clock();
    s->prompt=n;
    int rc=0;
    unsigned pos=0;
    while (pos+1<n && pos<e->filled && ids[pos]==e->history[pos]) ++pos;
    if (pos<e->filled && engine_rewind(e,pos)) {
        pos=engine_restore_prompt(e,pos);
        if (!pos) k8n_reset(e);
    }
    s->reused=pos;
    memcpy(e->history,ids,n*sizeof *ids);
    while (pos+1<n) {
        if (poll && poll(user)) {rc=K8N_CANCELLED;goto done;}
        unsigned take=n-pos-1;
        if (take>e->prefill_chunk) take=e->prefill_chunk;
        if (engine_step(e,pos,ids+pos,take,NULL)) {rc=K8N_BACKEND;goto done;}
        pos+=take;
    }
    engine_save_prompt(e,pos,limit);
    unsigned misses=0;
    while (s->generated<limit) {
        if (poll && poll(user)) {rc=K8N_CANCELLED;break;}
        int32_t batch[1+K8N_LOOKAHEAD], pred[1+K8N_LOOKAHEAD];
        unsigned budget=limit-s->generated-1;
        if (budget>e->cfg.draft) budget=e->cfg.draft;
        if (misses>=3) budget=0;
        batch[0]=e->history[pos];
        unsigned guesses=k8n_guess(e->history,pos+1,budget,batch+1);
        s->proposed+=guesses;
        ++s->passes;
        if (engine_step(e,pos,batch,guesses+1,pred)) {rc=K8N_BACKEND;break;}
        unsigned evaluated=pos+1+guesses;
        for (unsigned i=0;i<=guesses;++i) {
            int32_t token=pred[i];
            if ((uint32_t)token>=e->info.vocab) {rc=K8N_BACKEND;break;}
            ++pos;
            if (engine_end(e,token)) {s->eos=1;break;}
            e->history[pos]=token;
            if (!s->generated) s->first_us=k8n_clock()-start;
            ++s->generated;
            rc=engine_emit(e,token,emit,user);
            if (rc || (poll && poll(user))) {if (!rc) rc=K8N_CANCELLED;break;}
            if (i<guesses) {
                if (token!=batch[i+1]) {++misses;break;}
                ++s->accepted;
                misses=0;
            }
        }
        if (pos<evaluated && engine_rewind(e,pos)) rc=K8N_BACKEND;
        if (s->eos || rc) break;
    }
done:
    if (rc) k8n_reset(e);
    else e->filled=pos;
    s->total_us=k8n_clock()-start;
    return rc;
}
