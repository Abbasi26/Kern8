#include "lite.h"
#include <assert.h>
#include <stdio.h>

static void check_rows(void) {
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
    k8n_engine e={0};
    e.cfg.kv_mib=1;
    assert(!choose_cache(&e,900000,32,4) && e.info.kv==K8N_Q8);
    assert(choose_cache(&e,2000000,32,4)==K8N_BUDGET);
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
    assert(k8n_abi()==1 && !k8n_open(argv[1],&cfg,&engine));
    int32_t tokens[128];
    uint32_t n;
    assert(!k8n_tokenize(engine,"Once upon a time",0,tokens,128,&n) && n==5);
    k8n_stats st={0};
    st.size=sizeof st;
    int cancel=1;
    assert(k8n_generate(engine,tokens,n,5,receive,NULL,&cancel,&st)==K8N_CANCELLED);
    cancel=0;
    assert(!k8n_generate(engine,tokens,n,1,receive,NULL,&cancel,&st) && !st.reused);
    assert(!k8n_generate(engine,tokens,n,1,receive,NULL,&cancel,&st) && st.reused==4);
    k8n_close(engine);
    puts("ABI cancellation and reuse passed");
}
