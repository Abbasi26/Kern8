/* Single-sequence, dense LLaMA decoder. Scratch size is independent of context. */
#include "lite.h"
#define SINK 8u
#define RECENT 32u
#define RING (RECENT+K8N_LOOKAHEAD)
#define HOT (SINK+RING)
int engine_start(k8n_engine *e,const char *file) {
    if (e->cfg.threads>64 || sizeof(size_t)<8) return K8N_INVALID;
    lite *m=calloc(1,sizeof *m);
    if (!m) return K8N_BACKEND;
    e->state=m;
    e->prefill_chunk=1; /* Lite runs serially. Poll between prompt tokens. */
    int train=lite_read(m,file);
    if (!train || !lite_vocab(m)) return K8N_MODEL;
    if ((unsigned)train<e->info.context) e->info.context=(unsigned)train;
    e->info.backend="kern8-c17";
    e->info.vocab=m->vocab;
    uint64_t rows=(uint64_t)e->info.context*m->depth*2;
    int rc=choose_cache(e,rows*m->kv_dim,m->kv_dim,4);
    if (rc) return rc;
    m->row=(size_t)(e->info.kv_bytes/rows);
    unsigned ctx=e->info.context;
    m->layer_bytes=ctx*m->row;
    if (e->info.kv==K8N_Q4) {
        /* Reserve space for rollback during speculative verification. */
        m->hot_bytes=(size_t)(ctx<HOT?ctx:HOT)*m->kv_dim*4;
        m->row=m->kv_dim/16*12;
        unsigned cold=ctx>SINK+RECENT ? ctx-SINK-RECENT : 0;
        m->layer_bytes=m->hot_bytes+cold*m->row;
        e->info.kv_bytes=2*m->layer_bytes*m->depth;
        if (e->cfg.kv_mib && e->info.kv_bytes>((uint64_t)e->cfg.kv_mib<<20))
            return K8N_BUDGET;
    }
    m->keys=calloc(m->depth,m->layer_bytes);
    m->values=calloc(m->depth,m->layer_bytes);
    m->work=calloc(6*m->dim+2*m->ff+m->vocab,sizeof(float));
    if (!m->keys || !m->values || !m->work) return K8N_BACKEND;
    unsigned n=e->cfg.threads ? e->cfg.threads : lite_auto_threads(m->dim);
    if (n>1) m->team=lite_team(n);
    if (!m->team && e->cfg.threads>1) return K8N_BACKEND;
    e->cfg.threads=m->team ? n : 1;
    if (e->cfg.gpu_layers) {
#ifdef K8_CUDA
        unsigned max=m->ff>m->dim?m->ff:m->dim;
        m->gpu=k8_gpu_new(m->vocab>max?m->vocab:max);
        if (!m->gpu || !k8_gpu_upload(m->gpu,&m->output)) return K8N_BACKEND;
        for (unsigned i=0;i<m->depth && i<e->cfg.gpu_layers;++i) {
            layer *b=&m->blocks[m->depth-i-1];
            matrix *weights[]={&b->q,&b->k,&b->v,&b->o,&b->up,&b->gate,&b->down};
            for (unsigned j=0;j<7;++j)
                if (!k8_gpu_upload(m->gpu,weights[j])) return K8N_BACKEND;
        }
        e->info.backend="kern8-cuda";
#else
        return K8N_BACKEND;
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
        if (pos<=SINK) m->high_water=pos;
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
static void rotate(lite *m,unsigned pos,float *q,float *k) {
    for (unsigned i=0;i<m->width;i+=2) {
        float angle=pos*powf(m->base,-(float)i/m->width);
        float c=cosf(angle),s=sinf(angle);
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
    if (pos+1>m->high_water) m->high_water=pos+1;
    lite_expand(&m->embedding,(unsigned)token,x);
    for (unsigned l=0;l<m->depth;++l) {
        layer *b=&m->blocks[l];
        rms(m,&b->an,x,a);
        if (!mul(m,&b->q,a,q) || !mul(m,&b->k,a,k) || !mul(m,&b->v,a,v)) return K8N_BACKEND;
        rotate(m,pos,q,k);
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
