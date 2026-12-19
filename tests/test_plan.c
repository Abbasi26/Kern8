#include "k8_plan.h"
#include <stdio.h>
#define CHECK(x) do { if (!(x)) {fprintf(stderr,"Failure at line %d\n",__LINE__);return 1;} } while (0)
int main(void) {
    k8_input in = {7168,4797,640,768,3583,512};
    k8_result r;
    CHECK(k8_plan(&in,&r)==K8_CANDIDATE);
    CHECK(r.kv_mib==576 && r.context==4096 && r.max_context==4096);
    CHECK(r.required_mib==6781 && r.spare_mib==387);
    in.prompt_tokens++;
    CHECK(k8_plan(&in,&r)==K8_NO_ROOM && r.spare_mib==-189 && r.kv_mib==1152);
    CHECK(r.alternate_context==4352 && r.alternate_spare_mib==351);
    in.prompt_tokens=7679;
    CHECK(k8_plan(&in,&r)==K8_NO_ROOM && !r.alternate_context);
    in.available=7357;
    CHECK(k8_plan(&in,&r)==K8_CANDIDATE && r.spare_mib==0);
    in.available=0;
    CHECK(k8_plan(&in,&r)==K8_NO_ROOM && r.max_context==0);
    in.available=8192; in.weights=2385; in.prompt_tokens=15871;
    CHECK(k8_plan(&in,&r)==K8_CANDIDATE && r.context==16384 && r.max_context==16384);
    in.prompt_tokens=32255;
    CHECK(k8_plan(&in,&r)==K8_NO_ROOM && r.kv_mib==4608);
    in.prompt_tokens++;
    CHECK(k8_plan(&in,&r)==K8_CONTEXT_LIMIT && !r.context);
    in.prompt_tokens=UINT32_MAX;
    CHECK(k8_plan(&in,&r)==K8_CONTEXT_LIMIT && r.context==0);
    in.prompt_tokens=0; in.weights=in.scratch=in.margin=UINT32_MAX;
    CHECK(k8_plan(&in,&r)==K8_NO_ROOM && r.required_mib==3ULL*UINT32_MAX+288);
    in.output_tokens=0;
    CHECK(k8_plan(&in,&r)==K8_INVALID && !r.required_mib);
    CHECK(k8_plan(NULL,&r)==K8_INVALID && k8_plan(&in,NULL)==K8_INVALID);
    puts("k8_plan OK");
    return 0;
}
