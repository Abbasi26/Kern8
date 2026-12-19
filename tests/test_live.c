#include "k8_live.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) {fprintf(stderr,"failed at line %d\n",__LINE__);return 1;} } while (0)
static int emit(void *user,const char *s,size_t n) {
    (void)user;
    fwrite(s,1,n,stdout);
    return 0;
}
static int cancel(void *user) { (void)user;return 1; }
int main(int argc,char **argv) {
    int ids[K8_TOKENS]={0};
    k8_pending jobs[K8_PENDING]={0};
    k8_profile p={250,20,10,90};
    k8_choice r;
    for (unsigned i=0;i<K8_PENDING;++i) {
        jobs[i].job.tokens=ids;
        jobs[i].job.length=100;
        jobs[i].job.output=2;
        jobs[i].job.weight=1;
    }
    jobs[63].job.due_ms=550;
    CHECK(k8_live_abi()==1);
    CHECK(!k8_choose(jobs,64,NULL,&p,1024,5000,K8_OPT,&r) && r.index==63 && r.window==8);
    CHECK(!k8_choose(jobs,64,&jobs[0].job,&p,1024,5000,K8_ROBUST,&r) && r.prefix==99);
    jobs[23].age_ms=5001;
    CHECK(!k8_choose(jobs,64,NULL,&p,1024,5000,K8_EDF_PREFIX,&r) && r.index==23 && r.forced);
    CHECK(k8_choose(jobs,65,NULL,&p,1024,0,K8_OPT,&r)==K8_ARGUMENT);
    CHECK(k8_choose(jobs,2,NULL,&p,102,0,K8_OPT,&r)==K8_CONTEXT);
    k8_usage u={60,10,K8_EOS,120,250};
    k8_observe(&p,100,80,&u);
    CHECK(p.reuse_pct==70 && p.decode_tps==25 && p.prefill_tps==313);
    u.fresh=-1;
    k8_observe(&p,100,80,&u);
    CHECK(p.reuse_pct==35);
    puts("live decisions OK");
    if (argc==1) return 0;
    k8_endpoint ep={(unsigned)atoi(argv[1]),30000,NULL,NULL};
    k8_props props;
    unsigned n=0;
    CHECK(!k8_live_init());
    CHECK(!k8_properties(&ep,&props));
    CHECK(!k8_prepare(&ep,"[{\"role\":\"user\",\"content\":\"Once upon a time\"}]",ids,props.context,&n));
    CHECK(n>0 && n+16<props.context);
    k8_job job={ids,n,16,0,1};
    CHECK(!k8_generate(&ep,&job,0,0,42,emit,&u));
    printf("\ncontext=%u slots=%u prompt=%u generated=%u stop=%u\n",props.context,props.slots,n,u.predicted,u.stop);
    CHECK(u.predicted>0 && u.predicted<=16 && u.stop);
    ep.poll=cancel;
    CHECK(k8_generate(&ep,&job,0,0,42,emit,&u)==K8_CANCELLED);
    k8_live_shutdown();
    return 0;
}
