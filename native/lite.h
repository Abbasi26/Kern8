#ifndef K8_LITE_H
#define K8_LITE_H
#include "internal.h"
#include "kblocks.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    const unsigned char *p;
    uint32_t cols,rows,type;
    uint64_t stride;
    void *device;
} matrix;
typedef struct { matrix q,k,v,o,an,gate,up,down,fn; } layer;
typedef struct { const char *s; unsigned len; float score; } piece;
typedef struct {
    const unsigned char *mapping;
    size_t size;
    unsigned dim,ff,heads,kv,depth,width,kv_dim,bos,eos,vocab;
    float eps,base;
    unsigned add_bos,add_space,add_eos,max_piece;
    piece *words;
    unsigned *table,mask;
    int32_t bytes[256];
    matrix embedding,output,norm;
    layer *blocks;
    unsigned char *keys,*values;
    size_t row,layer_bytes,hot_bytes;
    unsigned high_water,prompt_boundary,prompt_rows;
    float *work;
    struct team *team;
    void *gpu;
} lite;
/* Pure policy: explicit payload cap (0 = no cap), measured free bytes. */
static inline uint64_t lite_auto_gpu_budget(uint64_t cap,uint64_t free_bytes) {
    uint64_t reserve=64ull<<20;
    uint64_t available=free_bytes>reserve?free_bytes-reserve:0;
    return cap && cap<available?cap:available;
}
unsigned lite_auto_threads(unsigned dim);
struct team *lite_team(unsigned count);
size_t lite_team_bytes(unsigned count);
uint64_t lite_tokenizer_peak(const lite *m,unsigned context);
void lite_join(struct team *t);
void lite_project(struct team *t,const matrix *w,const float *x,float *out);
int lite_read(lite *m,const char *path);
void lite_release(lite *m);
void lite_matvec(const matrix *w,const float *x,float *y);
void lite_expand(const matrix *w,unsigned row,float *out);
void lite_pack(unsigned char *dst,const float *src,unsigned n,unsigned fmt);
void lite_unpack(float *dst,const unsigned char *src,unsigned n,unsigned fmt);
void lite_archive(unsigned char *p,const float *src,unsigned n);
void lite_restore(float *dst,const unsigned char *p,unsigned n);
int lite_vocab(lite *m);
#ifdef K8_CUDA
#ifdef __cplusplus
extern "C" {
#endif
int k8_gpu_probe(k8n_memory *report);
void *k8_gpu_new(unsigned max_dim);
int k8_gpu_upload(void *g,matrix *m);
int k8_gpu_mul(void *g,const matrix *m,const float *x,float *y);
void k8_gpu_free(void *g);
#ifdef __cplusplus
}
#endif
#endif
#endif
