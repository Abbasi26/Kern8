/* Single-sequence, dense LLaMA decoder. Scratch size is independent of context. */
#include "lite.h"
#define SINK 8u
#define RECENT 32u
#define RING (RECENT+K8N_LOOKAHEAD)
#define HOT (SINK+RING)
static unsigned max_vector(const lite *m) {
    unsigned n=m->ff>m->dim?m->ff:m->dim;
    return m->vocab>n?m->vocab:n;
}
static uint64_t matrix_bytes(const matrix *w) {
    return w->stride*w->rows;
}
static unsigned work_floats(const lite *m) {
    return 6*m->dim+2*m->ff+m->vocab+3*m->width/2;
}
/* Estimate exactly the explicit payloads, not malloc/page rounding or driver
   bookkeeping. Keep the whole mapped file in the RAM estimate even on GPU:
   there is no residency guarantee and the loader does not release that map. */
static void footprint(k8n_engine *e,lite *m,unsigned n) {
    k8n_memory *p=&e->memory;
    p->context=e->info.context;
    p->threads=n;
    p->model_bytes=m->size;
    unsigned table_size=1;
    while (table_size<2*m->vocab) table_size*=2;
    p->host_aux_bytes=sizeof *e+sizeof *m+(uint64_t)m->vocab*sizeof(piece)+
        (uint64_t)table_size*sizeof(unsigned)+(uint64_t)m->depth*sizeof(layer)+
        (uint64_t)work_floats(m)*sizeof(float)+
        (uint64_t)p->context*sizeof(int32_t)+lite_team_bytes(n);
    p->tokenizer_peak_bytes=lite_tokenizer_peak(m,e->limited ? p->context : 0);
}
/* The GPU owns the output head, the selected suffix, and two activation vectors.
   A zero-layer plan needs none of these. No CUDA allocations occur here. */
static void gpu_footprint(k8n_memory *p,lite *m,unsigned layers) {
    p->gpu_layers=layers;
    p->gpu_weight_bytes=p->gpu_scratch_bytes=p->gpu_required_bytes=0;
    if (!layers) return;
    p->gpu_weight_bytes=matrix_bytes(&m->output);
    for (unsigned i=0;i<layers;++i) {
        layer *b=&m->blocks[m->depth-i-1];
        p->gpu_weight_bytes+=matrix_bytes(&b->q)+matrix_bytes(&b->k)+matrix_bytes(&b->v)+
            matrix_bytes(&b->o)+matrix_bytes(&b->up)+matrix_bytes(&b->gate)+matrix_bytes(&b->down);
    }
    p->gpu_scratch_bytes=(uint64_t)max_vector(m)*sizeof(float)*2;
    p->gpu_required_bytes=p->gpu_weight_bytes+p->gpu_scratch_bytes;
}
static void gpu_status_requested(k8n_memory *p) {
#ifdef K8_CUDA
    p->gpu_status=K8N_GPU_UNAVAILABLE;
#else
    p->gpu_status=K8N_GPU_NOT_BUILT;
#endif
}
/* Explicit cap bounds payload. With a verified device, reserve 64 MiB from
   observed free VRAM for allocation granularity and driver overhead. */
static int auto_gpu(k8n_engine *e,lite *m) {
    k8n_memory *p=&e->memory;
    gpu_status_requested(p);
    uint64_t cap=e->limits.vram_bytes;
    int verified=0;
#ifdef K8_CUDA
    verified=k8_gpu_probe(p);
    if (verified) cap=lite_auto_gpu_budget(cap,p->gpu_free_bytes);
#endif
    /* Without a device, report only the hypothetical candidate under an
       explicitly supplied cap (if any), never admit execution. */
    for (unsigned n=m->depth;n;--n) {
        gpu_footprint(p,m,n);
        if (p->gpu_required_bytes<=cap) break;
    }
    if (p->gpu_required_bytes>cap) gpu_footprint(p,m,0);
    if (!verified) return K8N_BACKEND;
    return p->gpu_layers?K8N_OK:K8N_BUDGET;
}
static void cache_layout(lite *m,unsigned ctx,unsigned fmt,size_t *row,size_t *hot,size_t *layer) {
    *hot=0;
    if (fmt==K8N_Q4) {
        *hot=(size_t)(ctx<HOT?ctx:HOT)*m->kv_dim*4;
        *row=m->kv_dim/16*12;
        unsigned cold=ctx>SINK+RECENT ? ctx-SINK-RECENT : 0;
        *layer=*hot+cold * *row;
    } else {
        *row=fmt==K8N_FULL ? (size_t)m->kv_dim*4 : m->kv_dim/32*(fmt==K8N_Q8?34:18);
        *layer=ctx * *row;
    }
}
static int admit_cache(k8n_engine *e,lite *m) {
    k8n_memory *p=&e->memory;
    uint64_t base=p->model_bytes+p->host_aux_bytes+p->tokenizer_peak_bytes;
    uint64_t kv_budget=e->cfg.kv_mib ? (uint64_t)e->cfg.kv_mib<<20 : UINT64_MAX;
    uint64_t min=UINT64_MAX;
    for (unsigned fmt=K8N_FULL;fmt<=K8N_Q4_RAW;++fmt) {
        if (fmt==K8N_Q4_RAW && e->cfg.kv!=fmt) continue;
        if (e->cfg.kv && e->cfg.kv!=fmt) continue;
        if (fmt!=K8N_FULL && m->kv_dim%32) continue;
        size_t row,hot,layer;
        cache_layout(m,p->context,fmt,&row,&hot,&layer);
        uint64_t bytes=(uint64_t)layer*m->depth*2;
        if (bytes<min) {
            min=bytes;
            p->kv=fmt;
            p->kv_bytes=bytes;
            p->host_required_bytes=base+bytes;
        }
        if (bytes>kv_budget || (e->limits.ram_bytes && base+bytes>e->limits.ram_bytes)) continue;
        m->row=row;m->hot_bytes=hot;m->layer_bytes=layer;
        e->info.kv=p->kv=fmt;
        e->info.kv_bytes=p->kv_bytes=bytes;
        p->host_required_bytes=base+bytes;
        return 0;
    }
    return K8N_BUDGET;
}
int engine_start(k8n_engine *e,const char *file) {
    if (e->cfg.threads>64 || sizeof(size_t)<8) return K8N_INVALID;
    lite *m=calloc(1,sizeof *m);
    if (!m) return K8N_BACKEND;
    e->state=m;
    e->prefill_chunk=1; /* Lite runs serially. Poll between prompt tokens. */
    int train=lite_read(m,file);
    if (!train) return K8N_MODEL;
    if ((unsigned)train<e->info.context) e->info.context=(unsigned)train;
    e->info.backend="kern8-c17";
    e->info.vocab=m->vocab;
    unsigned n=e->cfg.threads ? e->cfg.threads : lite_auto_threads(m->dim);
    footprint(e,m,n);
    int automatic=e->cfg.gpu_layers==K8N_GPU_LAYERS_AUTO;
    if (!automatic && e->cfg.gpu_layers) {
        gpu_footprint(&e->memory,m,e->cfg.gpu_layers<m->depth?e->cfg.gpu_layers:m->depth);
        gpu_status_requested(&e->memory);
    }
    int rc=admit_cache(e,m);
    if (rc) return rc;
    if (e->limits.vram_bytes && e->memory.gpu_required_bytes>e->limits.vram_bytes)
        return K8N_BUDGET;
    if (!lite_vocab(m)) return K8N_MODEL;
    if (automatic) {
        rc=auto_gpu(e,m);
        if (rc) return rc;
    } else if (e->memory.gpu_layers) {
#ifdef K8_CUDA
        if (!k8_gpu_probe(&e->memory)) return K8N_BACKEND;
        if (e->memory.gpu_required_bytes>e->memory.gpu_free_bytes) return K8N_BUDGET;
#else
        return K8N_BACKEND;
#endif
    }
    if (e->plan_only) return 0;
    m->keys=calloc(m->depth,m->layer_bytes);
    m->values=calloc(m->depth,m->layer_bytes);
    m->work=calloc(work_floats(m),sizeof(float));
    if (!m->keys || !m->values || !m->work) return K8N_BACKEND;
    float *freq=m->work+6*m->dim+2*m->ff+m->vocab;
    for (unsigned i=0;i<m->width;i+=2) freq[i/2]=powf(m->base,-(float)i/m->width);
    if (n>1) m->team=lite_team(n);
    if (!m->team && e->cfg.threads>1) return K8N_BACKEND;
    e->cfg.threads=m->team ? n : 1;
    if (e->memory.gpu_layers) {
#ifdef K8_CUDA
        m->gpu=k8_gpu_new(max_vector(m));
        if (!m->gpu || !k8_gpu_upload(m->gpu,&m->output)) return K8N_BACKEND;
        for (unsigned i=0;i<e->memory.gpu_layers;++i) {
            layer *b=&m->blocks[m->depth-i-1];
            matrix *weights[]={&b->q,&b->k,&b->v,&b->o,&b->up,&b->gate,&b->down};
            for (unsigned j=0;j<7;++j)
                if (!k8_gpu_upload(m->gpu,weights[j])) return K8N_BACKEND;
        }
        e->info.backend="kern8-cuda";
#endif
    }
    return 0;
}
void engine_stop(k8n_engine *e) {
    lite *m=e->state;
    if (!m) return;
#ifdef K8_CUDA
    k8_gpu_free(m->gpu);
#endif
    lite_join(m->team);
    free(m->work);free(m->keys);free(m->values);
    lite_release(m);free(m);
}
int engine_rewind(k8n_engine *e,unsigned pos) {
    lite *m=e->state;
    if (e->info.kv==K8N_Q4) {
        if (pos<=SINK) {
            m->high_water=pos;
            m->prompt_rows=0;
        }
        else if (m->high_water>HOT && m->high_water>pos+K8N_LOOKAHEAD)
            return K8N_BACKEND; /* Core replays if a required exact row was evicted. */
    }
    return 0;
}
static int mul(lite *m,const matrix *w,const float *x,float *out) {
#ifdef K8_CUDA
    if (w->device) return k8_gpu_mul(m->gpu,w,x,out);
#endif
    lite_project(m->team,w,x,out);
    return 1;
}
static void rms(lite *m,const matrix *w,const float *in,float *out) {
    float sum=0;
    for (unsigned i=0;i<m->dim;++i) sum+=in[i]*in[i];
    float scale=1/sqrtf(sum/m->dim+m->eps);
    const float *weights=(const float *)w->p;
    for (unsigned i=0;i<m->dim;++i) out[i]=in[i]*scale*weights[i];
}
static void rope_angles(lite *m,unsigned pos,const float *freq,float *angles) {
    for (unsigned i=0;i<m->width;i+=2) {
        float angle=pos*freq[i/2];
        angles[i]=cosf(angle);angles[i+1]=sinf(angle);
    }
}
static void rotate(lite *m,const float *angles,float *q,float *k) {
    for (unsigned i=0;i<m->width;i+=2) {
        float c=angles[i],s=angles[i+1];
        for (unsigned j=i;j<m->dim;j+=m->width) {
            float x=q[j];
            q[j]=c*x-s*q[j+1];q[j+1]=s*x+c*q[j+1];
            if (j<m->kv_dim) {
                x=k[j];
                k[j]=c*x-s*k[j+1];k[j+1]=s*x+c*k[j+1];
            }
        }
    }
}
static size_t slot(lite *m,unsigned t) {
    unsigned index=t<SINK ? t : SINK+(t-SINK)%RING;
    return (size_t)index*m->kv_dim*4;
}
/* The first decode step consumes the final prompt token at 'pos'. Save only
   exact rows the ring may evict during this decode. The tail of each layer's
   archive above pos+limit cannot be written even by speculative batches.
   Reuse that space, never allocating a second cache or restoring a lossy row. */
static unsigned prompt_first(unsigned pos) {
    return pos>SINK+RECENT ? pos-RECENT : SINK;
}
static void copy_prompt(lite *m,int restore) {
    size_t bytes=(size_t)m->kv_dim*sizeof(float);
    unsigned first=prompt_first(m->prompt_boundary);
    for (unsigned l=0;l<m->depth;++l) {
        size_t base=l*m->layer_bytes;
        for (unsigned i=0;i<m->prompt_rows;++i) {
            size_t hot=base+slot(m,first+i);
            size_t tail=base+m->layer_bytes-(i+1)*bytes;
            size_t src=restore?tail:hot,dst=restore?hot:tail;
            memcpy(m->keys+dst,m->keys+src,bytes);
            memcpy(m->values+dst,m->values+src,bytes);
        }
    }
}
void engine_save_prompt(k8n_engine *e,unsigned pos,unsigned limit) {
    if (e->info.kv!=K8N_Q4) return;
    lite *m=e->state;
    m->prompt_rows=0;
    if (pos<=SINK || pos+limit<=HOT) return;
    unsigned first=prompt_first(pos);
    unsigned end=pos+limit-RING;
    if (end>pos) end=pos;
    if (end<=first) return;
    size_t spare=(e->info.context-pos-limit)*m->row;
    if ((size_t)(end-first)*m->kv_dim*sizeof(float)>spare) return;
    m->prompt_boundary=pos;
    m->prompt_rows=end-first;
    copy_prompt(m,0);
}
unsigned engine_restore_prompt(k8n_engine *e,unsigned matched) {
    lite *m=e->state;
    if (e->info.kv!=K8N_Q4 || !m->prompt_rows || matched<m->prompt_boundary) return 0;
    copy_prompt(m,1);
    m->prompt_rows=0;
    /* Earlier positions may require other exact rows we no longer have.
       Keep the rewind floor at this boundary until the ring moves forward. */
    m->high_water=m->prompt_boundary+K8N_LOOKAHEAD;
    return m->prompt_boundary;
}
static void attention(lite *m,unsigned fmt,size_t base,unsigned pos,
                      const float *q,float *k,float *v,float *out) {
    float peak[256],mass[256]={0};
    unsigned w=m->width,group=m->heads/m->kv;
    float scale=1/sqrtf((float)w);
    int window=fmt==K8N_Q4;
    size_t off=base+(window ? slot(m,pos) : pos*m->row);
    unsigned storage=window ? K8N_FULL : fmt;
    lite_pack(m->keys+off,k,m->kv_dim,storage);
    lite_pack(m->values+off,v,m->kv_dim,storage);
    if (window && pos>=SINK+RECENT) {
        unsigned t=pos-RECENT;
        size_t src=base+slot(m,t),dst=base+m->hot_bytes+(t-SINK)*m->row;
        lite_archive(m->keys+dst,(const float *)(m->keys+src),m->kv_dim);
        lite_archive(m->values+dst,(const float *)(m->values+src),m->kv_dim);
    }
    memset(out,0,m->dim*sizeof *out);
    for (unsigned h=0;h<m->heads;++h) peak[h]=-INFINITY;
    /* Streaming softmax. Expand each GQA row once for all query heads. */
    for (unsigned t=0;t<=pos;++t) {
        if (window && t>=SINK && t+RECENT<=pos) {
            size_t src=base+m->hot_bytes+(t-SINK)*m->row;
            lite_restore(k,m->keys+src,m->kv_dim);
            lite_restore(v,m->values+src,m->kv_dim);
        } else {
            size_t src=base+(window ? slot(m,t) : t*m->row);
            lite_unpack(k,m->keys+src,m->kv_dim,storage);
            lite_unpack(v,m->values+src,m->kv_dim,storage);
        }
        for (unsigned h=0;h<m->heads;++h) {
            unsigned j=h*w,r=h/group*w;
            float dot=0;
            for (unsigned i=0;i<w;++i) dot+=q[j+i]*k[r+i];
            dot*=scale;
            float old=1,now=1;
            if (dot>peak[h]) {old=expf(peak[h]-dot);peak[h]=dot;}
            else now=expf(dot-peak[h]);
            mass[h]=old*mass[h]+now;
            for (unsigned i=0;i<w;++i) out[j+i]=old*out[j+i]+now*v[r+i];
        }
    }
    for (unsigned h=0;h<m->heads;++h)
        for (unsigned i=0;i<w;++i) out[h*w+i]/=mass[h];
}
static int forward(k8n_engine *e,unsigned pos,int32_t token,int32_t *pred) {
    lite *m=e->state;
    unsigned d=m->dim;
    float *x=m->work,*a=x+d,*q=a+d,*k=q+d,*v=k+d,*y=v+d;
    float *gate=y+d,*up=gate+m->ff,*logits=up+m->ff;
    const float *freq=logits+m->vocab;
    float *angles=logits+m->vocab+m->width/2;
    rope_angles(m,pos,freq,angles);
    if (pos+1>m->high_water) m->high_water=pos+1;
    lite_expand(&m->embedding,(unsigned)token,x);
    for (unsigned l=0;l<m->depth;++l) {
        layer *b=&m->blocks[l];
        rms(m,&b->an,x,a);
        if (!mul(m,&b->q,a,q) || !mul(m,&b->k,a,k) || !mul(m,&b->v,a,v)) return K8N_BACKEND;
        rotate(m,angles,q,k);
        attention(m,e->info.kv,l*m->layer_bytes,pos,q,k,v,a);
        if (!mul(m,&b->o,a,y)) return K8N_BACKEND;
        for (unsigned i=0;i<d;++i) x[i]+=y[i];
        rms(m,&b->fn,x,a);
        if (!mul(m,&b->gate,a,gate) || !mul(m,&b->up,a,up)) return K8N_BACKEND;
        for (unsigned i=0;i<m->ff;++i) gate[i]=gate[i]/(1+expf(-gate[i]))*up[i];
        if (!mul(m,&b->down,gate,y)) return K8N_BACKEND;
        for (unsigned i=0;i<d;++i) x[i]+=y[i];
    }
    if (pred) {
        rms(m,&m->norm,x,a);
        if (!mul(m,&m->output,a,logits)) return K8N_BACKEND;
        unsigned best=0;
        for (unsigned i=0;i<m->vocab;++i) {
            if (!isfinite(logits[i])) return K8N_MODEL;
            if (logits[i]>logits[best]) best=i;
        }
        *pred=(int32_t)best;
    }
    return 0;
}
int engine_step(k8n_engine *e,unsigned pos,const int32_t *ids,unsigned n,int32_t *pred) {
    for (unsigned i=0;i<n;++i) {
        int rc=forward(e,pos+i,ids[i],pred ? pred+i : NULL);
        if (rc) return rc;
    }
    return 0;
}
