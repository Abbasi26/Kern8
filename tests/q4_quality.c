/* Compare next-token argmax on identical prefixes, even after a disagreement. */
#include "internal.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

enum { LENGTH=120, START=40 };
static k8n_engine *open_model(const char *file,unsigned fmt) {
    k8n_config cfg={sizeof cfg,128,1,0,fmt,0,0};
    k8n_engine *e=NULL;
    assert(!k8n_open(file,&cfg,&e));
    assert(e->info.context>=LENGTH);
    return e;
}
int main(int argc,char **argv) {
    assert(argc==2);
    const char *starts[]={"Once upon a time", "A girl called Lucy", "The dog ran home"};
    k8n_engine *full=open_model(argv[1],K8N_FULL);
    k8n_engine *raw=open_model(argv[1],K8N_Q4_RAW);
    k8n_engine *window=open_model(argv[1],K8N_Q4);
    unsigned old=0,current=0,total=0;
    for (unsigned j=0;j<3;++j) {
        int32_t ids[LENGTH+1];
        uint32_t n=0;
        assert(!k8n_tokenize(full,starts[j],0,ids,LENGTH,&n) && n<START);
        k8n_reset(full);k8n_reset(raw);k8n_reset(window);
        for (unsigned i=0;i<LENGTH;++i) {
            int32_t ref,a,b;
            assert(!engine_step(full,i,ids+i,1,&ref));
            assert(!engine_step(raw,i,ids+i,1,&a));
            assert(!engine_step(window,i,ids+i,1,&b));
            if (i<START) assert(b==ref);
            else {old+=a==ref;current+=b==ref;++total;}
            if (i+1>=n) ids[i+1]=ref;
        }
    }
    printf("Q4 parity %s positions 41-120 raw=%u hybrid=%u total=%u\n",argv[1],old,current,total);
    fflush(stdout);
    assert(current>old && current*100>=85*total);
    k8n_close(window);k8n_close(raw);k8n_close(full);
}
