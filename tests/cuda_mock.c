/* Test fixture, no real device access. */
#include <stddef.h>
#include <stdio.h>
struct CUctx_st {int i;};
static struct CUctx_st mock;
int cuInit(unsigned f){return f!=0;}
int cuDeviceGet(int *d,int i){*d=i;return i!=0;}
int cuDeviceGetName(char *p,int n,int d){snprintf(p,(size_t)n,"MOCK");return d;}
int cuDevicePrimaryCtxRetain(struct CUctx_st **c,int d){*c=&mock;return d;}
int cuCtxSetCurrent(struct CUctx_st *c){return c && c!=&mock;}
int cuMemGetInfo_v2(size_t *f,size_t *t){*f=7168ULL<<20;*t=8192ULL<<20;return 0;}
int cuDevicePrimaryCtxRelease_v2(int d){return d;}
