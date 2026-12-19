/* Identical teacher-forced English, German and code prefixes on real weights.
   Evaluate every next-token choice, including the first archived positions. */
#include "internal.h"
#include <assert.h>
#include <inttypes.h>
#include <stdio.h>
enum { LENGTH=128, EXACT=40 };
static k8n_engine *start(const char *file,unsigned mib) {
    k8n_config cfg={sizeof cfg,2048,4,0,K8N_AUTO,mib,0};
    k8n_engine *e=NULL;
    assert(!k8n_open(file,&cfg,&e));
    assert(e->info.context==2048 && e->info.kv==(mib?K8N_Q4:K8N_FULL));
    return e;
}
int main(int argc,char **argv) {
    assert(argc==2);
    k8n_engine *full=start(argv[1],0),*q4=start(argv[1],20);
    const char *starts[]={"Once upon a time, in a small village in the mountains,",
        "Wie funktioniert ein Computer? Ein Computer ist",
        "Write a C function to reverse a string.\n\n```c\n#include <string.h>\n"};
    printf("allocated full=%" PRIu64 " q4=%" PRIu64 "\n",full->info.kv_bytes,q4->info.kv_bytes);
    unsigned total=0,agree=0;
    for (unsigned j=0;j<3;++j) {
        int32_t ids[LENGTH+1];
        unsigned n=0,same=0;
        k8n_reset(full); k8n_reset(q4);
        assert(!k8n_tokenize(full,starts[j],0,ids,LENGTH,&n) && n && n<EXACT);
        for (unsigned i=0;i<LENGTH;++i) {
            int32_t a,b;
            assert(!engine_step(full,i,ids+i,1,&a));
            assert(!engine_step(q4,i,ids+i,1,&b));
            if (i<EXACT) assert(a==b);
            else {same+=a==b;++total;}
            if (i+1>=n) ids[i+1]=a;
        }
        agree+=same;
        printf("case %u: top1=%u/%u\n",j,same,LENGTH-EXACT);
        fflush(stdout);
    }
    printf("archived top1=%u/%u\n",agree,total);
    fflush(stdout);
    assert(agree*100>=85*total);
    k8n_close(q4);k8n_close(full);
}
