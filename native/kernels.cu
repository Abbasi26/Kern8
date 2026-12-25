#include "lite.h"
#include <cuda_runtime.h>
#include <cuda_fp16.h>

struct Device {
    float *x,*y;
    void *weights[256*7+1];
    unsigned count;
};

__global__ static void project(const unsigned char *weights,unsigned cols,unsigned stride,
                               unsigned type,const float *x,float *y) {
    const unsigned char *row=weights+(size_t)blockIdx.x*stride;
    unsigned lane=threadIdx.x;
    float sum=0;
    for (unsigned j=lane;j<cols;j+=128) {
        float a;
        if (type==0) a=((const float *)row)[j];
        else if (type==1) a=__half2float(((const __half *)row)[j]);
        else if (type==K8_Q4_K) {
            const unsigned char *p=row+(j/256)*K8_K4_BYTES;
            unsigned g=(j%256)/32;
            float scale=__half2float(*(const __half *)p)*k4_param(p,g,0);
            float offset=__half2float(*(const __half *)(p+2))*k4_param(p,g,1);
            a=scale*k4_code(p,j%256)-offset;
        } else if (type==K8_Q6_K) {
            const unsigned char *p=row+(j/256)*K8_K6_BYTES;
            float d=__half2float(*(const __half *)(p+208));
            a=d*(signed char)p[192+(j%256)/16]*k6_code(p,j%256);
        } else {
            const unsigned char *p=row+(j/32)*(type==8?34:18);
            float scale=__half2float(*(const __half *)p);
            int k;
            if (type==8) k=(signed char)p[2+j%32];
            else k=((p[2+j%16]>>(j%32<16?0:4))&15)-8;
            a=k*scale;
        }
        sum+=a*x[j];
    }
    __shared__ float partial[128];
    partial[lane]=sum;
    for (int step=64;step;step/=2) {
        __syncthreads();
        if (lane<(unsigned)step) partial[lane]+=partial[lane+step];
    }
    if (!lane) y[blockIdx.x]=partial[0];
}
extern "C" int k8_gpu_probe(k8n_memory *p) {
    int id;
    cudaDeviceProp prop;
    cudaFuncAttributes attrs;
    size_t available,total;
    if (cudaGetDevice(&id)!=cudaSuccess || cudaGetDeviceProperties(&prop,id)!=cudaSuccess)
        return 0;
    p->gpu_major=(unsigned)prop.major;p->gpu_minor=(unsigned)prop.minor;
    /* Check this actual kernel image, not just the published device CC. */
    if (cudaFuncGetAttributes(&attrs,project)!=cudaSuccess ||
        cudaMemGetInfo(&available,&total)!=cudaSuccess)
        return 0;
    p->gpu_free_bytes=(uint64_t)available;
    p->gpu_status=K8N_GPU_AVAILABLE;
    return 1;
}
extern "C" void k8_gpu_free(void *ptr) {
    Device *g=(Device *)ptr;
    if (!g) return;
    for (unsigned i=0;i<g->count;++i) cudaFree(g->weights[i]);
    cudaFree(g->x);cudaFree(g->y);free(g);
}
extern "C" void *k8_gpu_new(unsigned n) {
    Device *g=(Device *)calloc(1,sizeof(Device));
    if (!g || cudaMalloc(&g->x,n*4)!=cudaSuccess || cudaMalloc(&g->y,n*4)!=cudaSuccess) {
        k8_gpu_free(g);return nullptr;
    }
    return g;
}
extern "C" int k8_gpu_upload(void *ptr,matrix *m) {
    Device *g=(Device *)ptr;
    size_t bytes=m->stride*m->rows;
    if (g->count>=256*7+1 || cudaMalloc(&m->device,bytes)!=cudaSuccess) return 0;
    g->weights[g->count++]=m->device;
    return cudaMemcpy(m->device,m->p,bytes,cudaMemcpyHostToDevice)==cudaSuccess;
}
extern "C" int k8_gpu_mul(void *ptr,const matrix *m,const float *x,float *y) {
    Device *g=(Device *)ptr;
    if (cudaMemcpy(g->x,x,m->cols*4,cudaMemcpyHostToDevice)!=cudaSuccess) return 0;
    project<<<m->rows,128>>>((const unsigned char *)m->device,m->cols,(unsigned)m->stride,m->type,g->x,g->y);
    return cudaGetLastError()==cudaSuccess &&
        cudaMemcpy(y,g->y,m->rows*4,cudaMemcpyDeviceToHost)==cudaSuccess;
}
