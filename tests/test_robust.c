#include "k8_queue.h"
#include <stdio.h>
/* Cost in ms at 1000 tokens/s. First two share 90 of 100 tokens.
   Third has a 160 ms deadline. */
int main(void) {
    int a[100]={0},b[100]={0},c[30]={1};
    b[90]=1;
    k8_batch q={3,256,1000,1000,0,100,
                {{a,100,1,135,5},{b,100,1,135,5},{c,30,1,160,4}}};
    k8_result_queue r;
    for (int p=K8_OPT;p<=K8_ROBUST;++p) {
        if (k8_schedule(&q,0,K8_COLD,0,p,&r)) return 1;
        printf("policy=%d order=%u%u%u nominal=%u cold=%u\n",p,r.order[0]+1,r.order[1]+1,r.order[2]+1,r.points,r.cold_points);
        if (p==K8_OPT && (r.points!=14 || r.cold_points!=5)) return 1;
        if (p==K8_ROBUST && (r.points!=9 || r.cold_points!=9)) return 1;
    }
    return 0;
}
