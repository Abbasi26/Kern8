#include "k8_queue.h"
#include <stdio.h>
#define CHECK(x) do { if (!(x)) {fprintf(stderr,"Failure at line %d\n",__LINE__);return 1;} } while (0)
int main(void) {
    int a[]={0,1,2,3}, b[]={0,1,9,3}, c[]={5};
    k8_batch q={3,16,1000,1000,0,100,{{a,4,2,15,1},{b,4,2,15,1},{c,1,1,2,5}}};
    k8_result_queue r;
    CHECK(k8_schedule(&q,0,K8_COLD,0,K8_OPT,&r)==0);
    CHECK(r.order[0]==2 && r.finish_ms==12 && r.points==7 && r.permutations==6);
    CHECK(!k8_schedule(&q,0,K8_COLD,0,K8_FIFO,&r) && r.points==2);
    CHECK(!k8_schedule(&q,1,0,10,K8_PREFIX,&r) && r.order[0]==1 && r.reused==2);
    CHECK(!k8_schedule(&q,7,2,10,K8_OPT,&r) && !r.count);
    CHECK(k8_schedule(&q,0,0,0,K8_OPT,&r)==-1);
    CHECK(k8_schedule(&q,8,0,0,K8_OPT,&r)==-1);
    CHECK(!k8_schedule(&q,0,K8_COLD,0,K8_EDF_PREFIX,&r) && r.order[0]==2 && r.permutations==1);
    CHECK(!k8_schedule(&q,1,0,0,K8_EDF_PREFIX,&r) && r.order[0]==2);
    q.job[2].due_ms=15;
    CHECK(!k8_schedule(&q,1,0,0,K8_EDF_PREFIX,&r) && r.order[0]==1);
    q.job[0].due_ms=0;
    q.job[1].due_ms=UINT32_MAX;
    CHECK(!k8_schedule(&q,0,K8_COLD,0,K8_EDF_PREFIX,&r) && r.order[1]==1 && r.order[2]==0);
    q.job[0].due_ms=q.job[1].due_ms=15;
    q.job[2].due_ms=2;
    q.job[1].output=12;
    CHECK(k8_schedule(&q,0,K8_COLD,0,K8_OPT,&r)==2);
    q.job[1]=q.job[0];
    CHECK(!k8_schedule(&q,0,K8_COLD,0,K8_OPT,&r) && r.reused==3);
    q.job[1].output=UINT32_MAX;
    CHECK(k8_schedule(&q,0,K8_COLD,0,K8_OPT,&r)==2);
    q.count=K8_MAX;
    for (unsigned i=1;i<q.count;i++) q.job[i]=q.job[0];
    CHECK(!k8_schedule(&q,0,K8_COLD,0,K8_OPT,&r) && r.permutations==362880 && r.reused==24);
    q.count=10;
    CHECK(k8_schedule(&q,0,K8_COLD,0,K8_OPT,&r)==-1);
    CHECK(k8_schedule(NULL,0,0,0,0,NULL)==-1);
    puts("k8_queue OK");
    return 0;
}
