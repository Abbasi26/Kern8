/* Direct local binding to libllama b13491. No network or backend subprocess. */
#include "internal.h"
#include <llama.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <math.h>

typedef struct {
    struct llama_model *model;
    struct llama_context *ctx;
    struct llama_batch_ext *batch;
    const struct llama_vocab *vocab;
} direct;

static int head_width(struct llama_model *model,const char *field,int fallback) {
    char arch[64],key[128],value[32];
    int n=llama_model_meta_val_str(model,"general.architecture",arch,sizeof arch);
    if (n<1 || n>=(int)sizeof arch) return 0;
    snprintf(key,sizeof key,"%s.attention.%s_length",arch,field);
    n=llama_model_meta_val_str(model,key,value,sizeof value);
    if (n<0) return fallback;
    if (!n || n>=(int)sizeof value) return 0;
    long width=strtol(value,NULL,10);
    return width>0 && width<=16384 ? (int)width : 0;
}
int engine_start(k8n_engine *e,const char *file) {
    if (e->limited) return K8N_BACKEND; /* No false estimate for external allocations. */
    if (e->cfg.kv==K8N_Q4_RAW) return K8N_INVALID;
    direct *d=calloc(1,sizeof *d);
    if (!d) return K8N_BACKEND;
    e->state=d;
    const char *path=getenv("K8_BACKENDS");
    if (path && *path) ggml_backend_load_all_from_path(path);
    else ggml_backend_load_all();
    llama_backend_init();
    struct llama_model_params mp=llama_model_default_params();
    mp.n_gpu_layers=(int)e->cfg.gpu_layers;
    d->model=llama_model_load_from_file(file,mp);
    if (!d->model || llama_model_has_encoder(d->model) || !llama_model_has_decoder(d->model)
        || llama_model_is_recurrent(d->model) || llama_model_is_hybrid(d->model)) return K8N_MODEL;
    d->vocab=llama_model_get_vocab(d->model);
    int ctx=llama_model_n_ctx_train(d->model);
    int nh=llama_model_n_head(d->model),kv=llama_model_n_head_kv(d->model);
    int layers=llama_model_n_layer(d->model);
    if (!d->vocab || ctx<8 || nh<=0 || kv<=0 || kv>65536 || layers<=0 || layers>4096) return K8N_MODEL;
    if ((unsigned)ctx<e->info.context) e->info.context=(unsigned)ctx;
    int k=head_width(d->model,"key",llama_model_n_embd(d->model)/nh);
    int v=head_width(d->model,"value",k);
    if (k<=0 || k>16384 || k!=v) return K8N_MODEL;
    e->info.vocab=(unsigned)llama_vocab_n_tokens(d->vocab);
    e->info.backend="libllama";
    /* GGML may pad the allocated sequence beyond the usable limit. */
    unsigned padded=(e->info.context+255u)&~255u;
    int rc=choose_cache(e,(uint64_t)padded*layers*kv*k*2,(unsigned)k,2);
    if (rc) return rc;
    struct llama_context_params cp=llama_context_default_params();
    cp.n_ctx=e->info.context;
    cp.n_batch=K8N_CHUNK;
    cp.n_ubatch=K8N_CHUNK;
    cp.n_seq_max=1;
    cp.kv_unified=true;
    if (e->cfg.threads) cp.n_threads=cp.n_threads_batch=(int)e->cfg.threads;
    if (e->info.kv!=K8N_FULL) {
        cp.type_k=cp.type_v=e->info.kv==K8N_Q8 ? GGML_TYPE_Q8_0 : GGML_TYPE_Q4_0;
        cp.flash_attn_type=LLAMA_FLASH_ATTN_TYPE_ENABLED;
    }
    d->ctx=llama_init_from_model(d->model,cp);
    if (!d->ctx || !llama_get_memory(d->ctx)) return K8N_BACKEND;
    if (llama_n_ctx_seq(d->ctx)<e->info.context) e->info.context=llama_n_ctx_seq(d->ctx);
    d->batch=llama_batch_ext_init(d->ctx);
    return d->batch ? 0 : K8N_BACKEND;
}
void engine_stop(k8n_engine *e) {
    direct *d=e->state;
    if (!d) return;
    if (d->batch) llama_batch_ext_free(d->batch);
    if (d->ctx) llama_free(d->ctx);
    if (d->model) llama_model_free(d->model);
    llama_backend_free();
    free(d);
}
int engine_tokens(k8n_engine *e,const char *s,int chat,int32_t *ids,uint32_t cap,uint32_t *n) {
    direct *d=e->state;
    char *buf=NULL;
    if (chat) {
        const char *tpl=chat==2 ? "chatml" : llama_model_chat_template(d->model,NULL);
        if (!tpl) return K8N_MODEL;
        struct llama_chat_message msg={"user",s};
        int count=llama_chat_apply_template(tpl,&msg,1,true,NULL,0);
        if (count<=0 || count>4194304) return K8N_MODEL;
        buf=malloc((size_t)count+1);
        if (!buf) return K8N_BACKEND;
        if (llama_chat_apply_template(tpl,&msg,1,true,buf,count+1)!=count) {
            free(buf); return K8N_MODEL;
        }
        buf[count]=0;
        s=buf;
    }
    int length=llama_tokenize(d->vocab,s,(int)strlen(s),ids,(int)cap,true,chat!=0);
    free(buf);
    if (length<1) return K8N_CONTEXT;
    *n=(uint32_t)length;
    return 0;
}
/* libllama owns its KV storage and handles prefix removal itself. */
void engine_save_prompt(k8n_engine *e,unsigned pos,unsigned limit) {
    (void)e; (void)pos; (void)limit;
}
unsigned engine_restore_prompt(k8n_engine *e,unsigned matched) {
    (void)e; (void)matched;
    return 0;
}
int engine_rewind(k8n_engine *e,unsigned pos) {
    direct *d=e->state;
    llama_memory_t mem=llama_get_memory(d->ctx);
    if (!pos) { llama_memory_clear(mem,false); return 0; }
    return llama_memory_seq_rm(mem,0,(llama_pos)pos,-1) ? 0 : K8N_BACKEND;
}
int engine_step(k8n_engine *e,unsigned pos,const int32_t *ids,unsigned n,int32_t *pred) {
    direct *d=e->state;
    llama_batch_ext_clear(d->batch);
    for (unsigned i=0;i<n;++i) {
        int idx=llama_batch_ext_add_token(d->batch,0,ids[i]);
        llama_pos p=(llama_pos)(pos+i);
        if (idx<0 || !llama_batch_ext_set_pos(d->batch,idx,&p) ||
            !llama_batch_ext_set_output_logits(d->batch,idx,pred!=NULL)) return K8N_BACKEND;
    }
    if (llama_process(d->ctx,LLAMA_PROCESS_TYPE_DECODE,d->batch)) return K8N_BACKEND;
    if (pred) for (unsigned i=0;i<n;++i) {
        const float *logits=llama_get_logits_ith(d->ctx,(int)i);
        if (!logits) return K8N_BACKEND;
        int best=0;
        for (unsigned j=1;j<e->info.vocab;++j) if (logits[j]>logits[best]) best=(int)j;
        if (!isfinite(logits[best])) return K8N_BACKEND;
        pred[i]=best;
    }
    return 0;
}
int engine_end(k8n_engine *e,int32_t token) {
    direct *d=e->state;
    return llama_vocab_is_eog(d->vocab,token);
}
int engine_emit(k8n_engine *e,int32_t token,k8n_emit emit,void *user) {
    direct *d=e->state;
    char small[256],*buf=small;
    int n=llama_token_to_piece(d->vocab,token,buf,sizeof small,0,false);
    if (n<0) {
        if (n < -1048576) return K8N_MODEL;
        buf=malloc((size_t)-n);
        if (!buf) return K8N_BACKEND;
        n=llama_token_to_piece(d->vocab,token,buf,-n,0,false);
    }
    int rc=n<0 ? K8N_MODEL : emit(user,token,buf,(uint32_t)n) ? K8N_CANCELLED : 0;
    if (buf!=small) free(buf);
    return rc;
}
