#include "lite.h"
#include <assert.h>
#include <stdio.h>

static void check_rows(void) {
    const uint64_t reserve=64ull<<20;
    assert(lite_auto_gpu_budget(0,0)==0);
    assert(lite_auto_gpu_budget(100,reserve-1)==0);
    assert(lite_auto_gpu_budget(100,reserve)==0);
    assert(lite_auto_gpu_budget(0,reserve+1)==1);
    assert(lite_auto_gpu_budget(90,reserve+100)==90);
    assert(lite_auto_gpu_budget(100,reserve+100)==100);
    assert(lite_auto_gpu_budget(101,reserve+100)==100);
    unsigned char raw[128]={0};
    float x[32],y[32],sum=0;
    for (unsigned i=0;i<32;++i) x[i]=(int)i-16;
    for (unsigned fmt=K8N_Q8;fmt<=K8N_Q4;++fmt) {
        lite_pack(raw,x,32,fmt);
        lite_unpack(y,raw,32,fmt);
        float ref=0;
        for (unsigned i=0;i<32;++i) {
            assert(fabsf(y[i]-x[i])<(fmt==K8N_Q8 ? 0.07f : 1.15f));
            ref+=y[i]*x[i];
        }
        matrix w={raw,32,1,fmt==K8N_Q8 ? 8u : 2u,fmt==K8N_Q8 ? 34u : 18u,NULL};
        lite_matvec(&w,x,&sum);
        assert(fabsf(sum-ref)<0.01f);
    }
    for (unsigned i=0;i<16;++i) {
        x[i]=-2.5f;
        x[i+16]=200.0f+i;
    }
    lite_archive(raw,x,32);
    lite_restore(y,raw,32);
    for (unsigned i=0;i<32;++i) assert(x[i]==y[i]);
    matrix w={raw,32,1,1,64,NULL};
    for (unsigned i=0;i<32;++i) {x[i]=(int)i-16;raw[i*2]=0;raw[i*2+1]=60;}
    lite_matvec(&w,x,&sum);
    assert(sum==-16);
    /* All half-precision encodings, including subnormals and both signs. */
    matrix one={raw,1,1,1,2,NULL};
    for (unsigned h=0;h<65536;++h) {
        raw[0]=(unsigned char)h;raw[1]=(unsigned char)(h>>8);
        lite_expand(&one,0,y);
        int exp=(h>>10)&31,m=h&1023;
        if (exp==31) {assert(!isfinite(y[0]));continue;}
        float expected=exp ? ldexpf((float)(m+1024),exp-25) : ldexpf((float)m,-24);
        if (h&32768) expected=-expected;
        assert(y[0]==expected && signbit(y[0])==signbit(expected));
    }
    k8n_engine e={0};
    e.cfg.kv_mib=1;
    assert(!choose_cache(&e,900000,32,4) && e.info.kv==K8N_Q8);
    assert(choose_cache(&e,2000000,32,4)==K8N_BUDGET);
}
static int interrupt_prompt(void *user) {
    return ++*(int *)user==3;
}
static int receive(void *user,int32_t token,const char *s,uint32_t n) {
    (void)s;(void)n;
    assert(token==432);
    return *(int *)user;
}
int main(int argc,char **argv) {
    check_rows();
    if (argc==1) return 0;
    k8n_config cfg={sizeof cfg,128,1,0,0,0,0};
    k8n_engine *engine=NULL;
    k8n_memory report={0};
    report.size=sizeof report;
    k8n_limits limits={sizeof limits,0,0};
    assert(!k8n_plan(argv[1],&cfg,&limits,&report));
    assert(report.context==128 && report.kv==K8N_FULL && report.kv_bytes==163840);
    assert(report.tokenizer_peak_bytes<1048576);
    uint64_t full=report.host_required_bytes;
    limits.ram_bytes=full-1;
    assert(!k8n_plan(argv[1],&cfg,&limits,&report) && report.kv==K8N_Q8);
    assert(report.host_required_bytes<full);
    assert(!k8n_open_limited(argv[1],&cfg,&limits,&report,&engine));
    k8n_info info;
    assert(!k8n_describe(engine,&info) && info.kv==report.kv && info.kv_bytes==report.kv_bytes);
    /* Limited tokenization cannot allocate beyond the effective context,
       even when the caller provides a much bigger output buffer. */
    char over[100001];
    int32_t long_ids[1024];
    uint32_t count=99;
    memset(over,'a',sizeof over-1);over[sizeof over-1]=0;
    assert(k8n_tokenize(engine,over,0,long_ids,1024,&count)==K8N_CONTEXT && !count);
    assert(!k8n_tokenize(engine,"Once upon a time",0,long_ids,1024,&count) && count==5);
    k8n_close(engine);engine=NULL;
    cfg.kv=K8N_FULL;
    assert(k8n_open_limited(argv[1],&cfg,&limits,&report,&engine)==K8N_BUDGET && !engine);
    assert(report.host_required_bytes==full);
    cfg.kv=K8N_AUTO;
    limits.ram_bytes=0;limits.vram_bytes=1;
    cfg.gpu_layers=1;
    assert(k8n_plan(argv[1],&cfg,&limits,&report)==K8N_BUDGET && report.gpu_required_bytes>1);
    uint64_t one=report.gpu_required_bytes;
    cfg.gpu_layers=2;
    limits.vram_bytes=1;
    assert(k8n_plan(argv[1],&cfg,&limits,&report)==K8N_BUDGET);
    uint64_t two=report.gpu_required_bytes;
    assert(two>one);
    cfg.gpu_layers=K8N_GPU_LAYERS_AUTO;
    limits.vram_bytes=one-1;
    assert(k8n_plan(argv[1],&cfg,&limits,&report)==K8N_BACKEND &&
        report.gpu_status==K8N_GPU_NOT_BUILT && report.gpu_layers==0 && !report.gpu_required_bytes);
    limits.vram_bytes=one;
    assert(k8n_plan(argv[1],&cfg,&limits,&report)==K8N_BACKEND &&
        report.gpu_layers==1 && report.gpu_required_bytes==one);
    limits.vram_bytes=two-1;
    assert(k8n_plan(argv[1],&cfg,&limits,&report)==K8N_BACKEND &&
        report.gpu_layers==1 && report.gpu_required_bytes==one);
    limits.vram_bytes=two;
    assert(k8n_open_limited(argv[1],&cfg,&limits,&report,&engine)==K8N_BACKEND &&
        !engine && report.gpu_layers==2 && report.gpu_required_bytes==two);
    assert(k8n_open(argv[1],&cfg,&engine)==K8N_INVALID && !engine);
    cfg.gpu_layers=0;limits.vram_bytes=0;
    limits.size=0;
    assert(k8n_plan(argv[1],&cfg,&limits,&report)==K8N_INVALID);
    limits.size=sizeof limits;report.size=0;
    assert(k8n_plan(argv[1],&cfg,&limits,&report)==K8N_INVALID);
    puts("ABI additive memory plan and budget admission passed");
    assert(k8n_abi()==1 && !k8n_open(argv[1],&cfg,&engine));
    int32_t tokens[128];
    uint32_t n;
    assert(!k8n_tokenize(engine,"Once upon a time",0,tokens,128,&n) && n==5);
    k8n_stats st={0};
    st.size=sizeof st;
    int cancel=0;
    assert(k8n_generate(engine,tokens,n,5,receive,interrupt_prompt,&cancel,&st)==K8N_CANCELLED);
    assert(st.generated==0 && cancel==3);
    cancel=1;
    assert(k8n_generate(engine,tokens,n,5,receive,NULL,&cancel,&st)==K8N_CANCELLED);
    cancel=0;
    assert(!k8n_generate(engine,tokens,n,1,receive,NULL,&cancel,&st) && !st.reused);
    assert(!k8n_generate(engine,tokens,n,1,receive,NULL,&cancel,&st) && st.reused==4);
    k8n_close(engine);
    puts("ABI cancellation and reuse passed");
}
