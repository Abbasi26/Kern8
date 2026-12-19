/* GGUF rows stay in their mapped representation, including during matvec. */
#include "lite.h"
#if (defined(__x86_64__) || defined(_M_X64)) && !defined(K8_SCALAR)
#include <emmintrin.h>
#define K8_SSE2 1
#endif
#if defined(__GNUC__) && defined(__x86_64__) && !defined(K8_SCALAR)
#include <immintrin.h>
__attribute__((target("avx2")))
static float dot8(const float *a,const float *b,unsigned n) {
    __m256 sum=_mm256_setzero_ps();
    unsigned i=0;
    for (;i+8<=n;i+=8)
        sum=_mm256_add_ps(sum,_mm256_mul_ps(_mm256_loadu_ps(a+i),_mm256_loadu_ps(b+i)));
    float lane[8];
    _mm256_storeu_ps(lane,sum);
    float v=0;
    for (unsigned j=0;j<8;++j) v+=lane[j];
    for (;i<n;++i) v+=a[i]*b[i];
    return v;
}
#endif
static float half(const unsigned char *p) {
    unsigned h=p[0]+256u*p[1],exp=(h>>10)&31,m=h&1023;
    if (exp==31) return NAN;
    if (!exp) {
        float v=(float)m*0x1p-24f;
        return h&32768 ? -v : v;
    }
    /* Exact IEEE binary16 -> binary32 conversion without a libm call. */
    uint32_t bits=((h&32768u)<<16) | ((exp+112u)<<23) | (m<<13);
    float v;
    memcpy(&v,&bits,sizeof v);
    return v;
}
static unsigned scale_bits(float x) {
    if (!isfinite(x) || x>65504) return 31744;
    if (x<0x1p-14f) return (unsigned)(x*16777216+0.5f);
    int exp;
    float f=frexpf(x,&exp);
    return (unsigned)(exp+13)*1024u+(unsigned)(f*2048+0.5f);
}
static void block(float *out,const unsigned char *p,int q8) {
    float d=half(p);
    if (q8) {
        for (unsigned i=0;i<32;++i) out[i]=d*(int8_t)p[i+2];
    } else {
        for (unsigned i=0;i<16;++i) {
            out[i]=d*((int)(p[i+2]&15)-8);
            out[i+16]=d*((p[i+2]>>4)-8);
        }
    }
}
void lite_unpack(float *dst,const unsigned char *p,unsigned n,unsigned fmt) {
    if (fmt==K8N_FULL) {memcpy(dst,p,n*4);return;}
    int q8=fmt==K8N_Q8;
    for (unsigned i=0;i<n;i+=32,p+=q8?34:18) block(dst+i,p,q8);
}
void lite_pack(unsigned char *p,const float *src,unsigned n,unsigned fmt) {
    if (fmt==K8N_FULL) {memcpy(p,src,n*4);return;}
    int q8=fmt==K8N_Q8,bound=q8?127:7;
    for (unsigned i=0;i<n;i+=32,p+=q8?34:18) {
        float peak=0;
        for (unsigned j=0;j<32;++j) {
            float v=fabsf(src[i+j]);
            if (!isfinite(v)) {peak=INFINITY;break;}
            if (v>peak) peak=v;
        }
        unsigned h=scale_bits(peak/bound);
        p[0]=(unsigned char)h;p[1]=(unsigned char)(h>>8);
        float d=half(p);
        for (unsigned j=0;j<32;++j) {
            float f=d>0 ? src[i+j]/d : 0;
            int k=f>bound ? bound : f< -bound ? -bound : (int)roundf(f);
            if (q8) p[2+j]=(unsigned char)k;
            else if (j<16) p[2+j]=(unsigned char)(k+8);
            else p[2+j-16]|=(unsigned char)((k+8)<<4);
        }
    }
}
void lite_expand(const matrix *w,unsigned row,float *out) {
    const unsigned char *p=w->p+w->stride*row;
    if (w->type==1) {
        for (unsigned i=0;i<w->cols;++i) out[i]=half(p+i*2);
    } else lite_unpack(out,p,w->cols,w->type==0?K8N_FULL:w->type==8?K8N_Q8:K8N_Q4);
}
void lite_matvec(const matrix *w,const float *x,float *y) {
    for (unsigned i=0;i<w->rows;++i) {
        const unsigned char *p=w->p+w->stride*i;
        float sum=0;
        if (w->type==0) {
            const float *a=(const float *)p;
#if defined(__GNUC__) && defined(__x86_64__) && !defined(K8_SCALAR)
            if (__builtin_cpu_supports("avx2")) {y[i]=dot8(a,x,w->cols);continue;}
#endif
            for (unsigned j=0;j<w->cols;++j) sum+=a[j]*x[j];
        } else if (w->type==1) {
            for (unsigned j=0;j<w->cols;++j) sum+=half(p+j*2)*x[j];
        } else {
            int q8=w->type==8;
            for (unsigned j=0;j<w->cols;j+=32,p+=q8?34:18) {
                float a[32];
                block(a,p,q8);
                for (unsigned k=0;k<32;++k) sum+=a[k]*x[j+k];
            }
        }
        y[i]=sum;
    }
}

/* Per-group affine cache codec. The GGUF Q4_0 weight layout stays unchanged. */
static void put_half(unsigned char *p,float x) {
    unsigned bits=scale_bits(fabsf(x)) | (x<0 ? 32768u : 0u);
    p[0]=(unsigned char)bits;p[1]=(unsigned char)(bits>>8);
}
void lite_archive(unsigned char *p,const float *src,unsigned n) {
    for (unsigned i=0;i<n;i+=16,p+=12) {
        float lo=src[i],hi=lo;
        for (unsigned j=1;j<16;++j) {
            float v=src[i+j];
            if (!isfinite(v)) {lo=hi=NAN;break;}
            if (v<lo) lo=v;
            if (v>hi) hi=v;
        }
        put_half(p,lo);
        put_half(p+2,(hi-lo)/15);
        float start=half(p),step=half(p+2);
        for (unsigned j=0;j<16;++j) {
            float f=step>0 ? (src[i+j]-start)/step : 0;
            unsigned q=!(f>0) ? 0 : f>=15 ? 15 : (unsigned)(f+0.5f);
            if (j&1) p[4+j/2]|=(unsigned char)(q<<4);
            else p[4+j/2]=(unsigned char)q;
        }
    }
}
void lite_restore(float *dst,const unsigned char *p,unsigned n) {
    for (unsigned i=0;i<n;i+=16,p+=12) {
        float start=half(p),step=half(p+2);
#ifdef K8_SSE2
        /* Read exactly eight packed bytes, including in the last group. */
        __m128i q=_mm_loadl_epi64((const __m128i *)(p+4));
        __m128i mask=_mm_set1_epi8(15),zero=_mm_setzero_si128();
        q=_mm_unpacklo_epi8(_mm_and_si128(q,mask),_mm_and_si128(_mm_srli_epi16(q,4),mask));
        __m128i a=_mm_unpacklo_epi8(q,zero),b=_mm_unpackhi_epi8(q,zero);
        __m128 bias=_mm_set1_ps(start),scale=_mm_set1_ps(step);
        __m128i groups[]={_mm_unpacklo_epi16(a,zero),_mm_unpackhi_epi16(a,zero),
                          _mm_unpacklo_epi16(b,zero),_mm_unpackhi_epi16(b,zero)};
        for (unsigned j=0;j<4;++j)
            _mm_storeu_ps(dst+i+j*4,_mm_add_ps(bias,_mm_mul_ps(scale,_mm_cvtepi32_ps(groups[j]))));
#else
        for (unsigned j=0;j<8;++j) {
            dst[i+2*j]=start+step*(p[4+j]&15);
            dst[i+2*j+1]=start+step*(p[4+j]>>4);
        }
#endif
    }
}
