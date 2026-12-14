#include "k8_queue.h"
#include <stdio.h>
#include <inttypes.h>
#include <stdlib.h>

/* Synthetic alternating tasks. First two families share a document.
   No dependence on an external tokenizer or a model. */
int main(int argc, char **argv) {
    const char *names[]={"fifo","prefix","optimal"};
    static int ids[6][1800];
    k8_batch b={6,4096,250,20,50,100,{{0}}};
    if (argc>2) return 2;
    if (argc==2) {
        char *end=NULL;
        long value=strtol(argv[1],&end,10);
        if (!argv[1][0] || *end || value<0 || value>100) return 2;
        b.reuse_pct=(unsigned)value;
    }
    for (unsigned i=0;i<b.count;i++) {
        unsigned n=i==5 ? 220:1800;
        for (unsigned k=0;k<n;++k)
            ids[i][k]=(int)(k<40 ? 1 : i==5 ? 99 : k<1700 ? 10+i%2 : 20+i);
        const k8_job item={ids[i],n,i==5?32u:96u,i==5?4000u:55000u,i==5?10u:1u};
        b.job[i]=item;
    }
    puts("policy,reuse_pct,prefill_tokens,reused_tokens,on_time,points,finish_ms,trials,order");
    for (int p=0;p<=K8_OPT;p++) {
        k8_result_queue r;
        if (k8_schedule(&b,0,K8_COLD,0,p,&r)) return 1;
        printf("%s,%u,%u,%u,%u,%u,%" PRIu64 ",%" PRIu64 ",",names[p],b.reuse_pct,
               r.prefill,r.reused,r.on_time,r.points,r.finish_ms,r.permutations);
        for (unsigned i=0;i<r.count;i++) printf("%s%u",i?"-":"",1+r.order[i]);
        puts("");
    }
    return 0;
}
