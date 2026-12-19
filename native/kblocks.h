#ifndef K8_KBLOCKS_H
#define K8_KBLOCKS_H
/* GGUF K-quants store 256 weights per superblock. Use byte addressing
   because rows of Q6_K are only two-byte aligned. */
#ifdef __CUDACC__
#define K8_INLINE static __host__ __device__ inline
#else
#define K8_INLINE static inline
#endif
enum { K8_Q4_K=12, K8_Q6_K=14, K8_K4_BYTES=144, K8_K6_BYTES=210 };

K8_INLINE unsigned k4_param(const unsigned char *p,unsigned group,unsigned minimum) {
    const unsigned char *s=p+4;
    unsigned lane=group%4+4*minimum;
    if (group<4) return s[lane]&63;
    unsigned low=(s[8+group%4]>>(4*minimum))&15;
    return low|((s[lane]>>6)<<4);
}
K8_INLINE int k4_code(const unsigned char *p,unsigned i) {
    unsigned packed=p[16+32*(i/64)+i%32];
    return (packed>>((i&32)?4:0))&15;
}
K8_INLINE int k6_code(const unsigned char *p,unsigned i) {
    unsigned low=(p[64*(i/128)+i%64]>>((i&64)?4:0))&15;
    unsigned high=(p[128+32*(i/128)+i%32]>>(2*((i/32)%4)))&3;
    return (int)(low+16*high)-32;
}
#undef K8_INLINE
#endif
