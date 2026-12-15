/* CUDA Driver API, x64 only. Driver is optional. This standalone tool
   runs BEFORE llama-server. Do not apply a second cold-start budget. */
#include "k8_plan.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <inttypes.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#define GET(name) GetProcAddress(lib,name)
typedef FARPROC symbol;
#else
#include <dlfcn.h>
#define GET(name) dlsym(lib,name)
typedef void *symbol;
#endif
typedef struct CUctx_st *context;
typedef int (*init_fn)(unsigned);
typedef int (*device_fn)(int*,int);
typedef int (*name_fn)(char*,int,int);
typedef int (*retain_fn)(context*,int);
typedef int (*set_fn)(context);
typedef int (*info_fn)(size_t*,size_t*);
typedef int (*release_fn)(int);
#define LOAD(type,id,name) type id; do { symbol ptr=GET(name); \
    if (!ptr || sizeof id!=sizeof ptr) {fprintf(stderr,"Missing %s\n",name);return 2;} \
    memcpy(&id,&ptr,sizeof id); } while(0)
#define TRY(call) do {int ec=(call); if(ec){fprintf(stderr,"%s: CUDA error %d\n",#call,ec);return 2;}}while(0)
int main(int argc,char **argv) {
    char *end=NULL;
    long idx=argc>1 ? strtol(argv[1],&end,10) : 0;
    if (sizeof(void*)!=8 || argc>2 || (argc>1 && (!*argv[1] || *end)) ||
        idx<0 || idx>255) { fputs("Usage: k8probe [device_index] (x64)\n",stderr);return 2; }
#ifdef _WIN32
    HMODULE lib=LoadLibraryExW(L"nvcuda.dll",NULL,LOAD_LIBRARY_SEARCH_SYSTEM32);
#else
    void *lib=dlopen("libcuda.so.1",RTLD_NOW|RTLD_LOCAL);
#endif
    if (!lib) {fputs("CUDA driver unavailable; no GPU estimate.\n",stderr);return 2;}
    LOAD(init_fn,init,"cuInit");
    LOAD(device_fn,device,"cuDeviceGet");
    LOAD(name_fn,getname,"cuDeviceGetName");
    LOAD(retain_fn,retain,"cuDevicePrimaryCtxRetain");
    LOAD(set_fn,set,"cuCtxSetCurrent");
    LOAD(info_fn,info,"cuMemGetInfo_v2");
    LOAD(release_fn,release,"cuDevicePrimaryCtxRelease_v2");
    int dev=0;
    context ctx=NULL;
    size_t free_b=0,total_b=0;
    char name[256]={0};
    TRY(init(0));
    TRY(device(&dev,(int)idx));
    TRY(getname(name,255,dev));
    TRY(retain(&ctx,dev));
    const int set_rc=set(ctx);
    const int info_rc=set_rc ? 0 : info(&free_b,&total_b);
    const int clear_rc=set_rc ? 0 : set(NULL);
    const int release_rc=release(dev);
    if (set_rc) fprintf(stderr,"cuCtxSetCurrent: CUDA error %d\n",set_rc);
    if (info_rc) fprintf(stderr,"cuMemGetInfo_v2: CUDA error %d\n",info_rc);
    if (clear_rc) fprintf(stderr,"Cannot clear CUDA context: CUDA error %d\n",clear_rc);
    if (release_rc) fprintf(stderr,"Cannot release CUDA context: CUDA error %d\n",release_rc);
    if (set_rc || info_rc || clear_rc || release_rc) return 2;
    if (!total_b || free_b>total_b || total_b/1048576>UINT32_MAX) {
        fputs("GPU measurement returned invalid memory totals.\n",stderr);return 2;
    }
    printf("CUDA %ld: %s, free %zu / %zu MiB. Estimates, cold start only.\n",
           idx,name,free_b/1048576,total_b/1048576);
    for (unsigned i=0;i<2;++i) {
        k8_input in={(uint32_t)(free_b/1048576),i?4797u:2385u,640,768,3584,512};
        k8_result r;
        k8_status state=k8_plan(&in,&r);
        printf("Qwen3-%uB Q4_K_M FP16-KV: 4096 %s (%+" PRId64 " MiB), max standard %u\n",
               i?8:4,state==K8_CANDIDATE?"candidate":"over budget",r.spare_mib,r.max_context);
    }
    return 0;
}
