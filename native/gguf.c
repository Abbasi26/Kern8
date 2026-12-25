/* Read-only GGUF v3 subset for dense, standard-RoPE LLaMA models.
   All model data are borrowed from a single mapping. */
#include "lite.h"
#include <stdio.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

static int map_file(lite *m,const char *file) {
#ifdef _WIN32
    int n=MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,file,-1,NULL,0);
    if (n<=0) return 0;
    wchar_t *path=malloc((size_t)n*sizeof *path);
    if (!path) return 0;
    HANDLE fd=INVALID_HANDLE_VALUE;
    if (MultiByteToWideChar(CP_UTF8,MB_ERR_INVALID_CHARS,file,-1,path,n)==n)
        fd=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,0,NULL);
    free(path);
    if (fd==INVALID_HANDLE_VALUE) return 0;
    LARGE_INTEGER size;
    if (!GetFileSizeEx(fd,&size) || size.QuadPart<24) {CloseHandle(fd);return 0;}
    HANDLE h=CreateFileMappingA(fd,NULL,PAGE_READONLY,0,0,NULL);
    CloseHandle(fd);
    if (!h) return 0;
    m->mapping=(const unsigned char *)MapViewOfFile(h,FILE_MAP_READ,0,0,0);
    CloseHandle(h);
    m->size=(size_t)size.QuadPart;
#else
    int fd=open(file,O_RDONLY);
    if (fd<0) return 0;
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size<24) {close(fd);return 0;}
    m->size=(size_t)st.st_size;
    void *p=mmap(NULL,m->size,PROT_READ,MAP_PRIVATE,fd,0);
    close(fd);
    if (p==MAP_FAILED) return 0;
    m->mapping=p;
#endif
    return m->mapping!=NULL;
}
void lite_release(lite *m) {
    if (m->mapping) {
#ifdef _WIN32
        UnmapViewOfFile(m->mapping);
#else
        munmap((void *)m->mapping,m->size);
#endif
    }
    free(m->words);free(m->table);free(m->blocks);
}
typedef struct {const unsigned char *p;size_t left;int bad;} reader;
static const unsigned char *take(reader *r,uint64_t n) {
    if (r->bad || n>r->left) {r->bad=1;return NULL;}
    const unsigned char *p=r->p;
    r->p+=n;
    r->left-=(size_t)n;
    return p;
}
static uint32_t u32(reader *r) {
    const void *p=take(r,4);
    uint32_t v=0;
    if (p) memcpy(&v,p,4);
    return v;
}
static uint64_t u64(reader *r) {
    const void *p=take(r,8);
    uint64_t v=0;
    if (p) memcpy(&v,p,8);
    return v;
}
static float f32(reader *r) {
    uint32_t bits=u32(r);
    float v;
    memcpy(&v,&bits,4);
    if (!isfinite(v)) r->bad=1;
    return v;
}
static int word(reader *r,char *s,size_t cap) {
    uint64_t n=u64(r);
    const void *p=take(r,n);
    if (!p || !n || n>=cap || memchr(p,0,(size_t)n)) return 0;
    memcpy(s,p,(size_t)n);s[n]=0;
    return 1;
}
static int skip(reader *r,unsigned type,uint64_t count) {
    static const unsigned sizes[]={1,1,2,2,4,4,4,1,0,0,8,8,8};
    if (type>=13 || type==9 || count>4000000) return 0;
    if (type==8) {
        while (count--) {uint64_t n=u64(r);if (!take(r,n)) return 0;}
        return 1;
    }
    return take(r,count*sizes[type])!=NULL;
}
static int portrait(lite *m,reader *r,unsigned n,unsigned *alignment) {
    unsigned arch=0,spm=0,train=0,rope=0,got_scores=0,got_words=0;
    unsigned flags_seen=0;
    m->add_bos=m->add_space=1;
    m->kv=UINT32_MAX;m->bos=1;m->eos=2;m->base=10000;m->eps=1e-5f;
    const unsigned char *scores=NULL;
    for (unsigned i=0;i<n;++i) {
        char k[256],v[64];
        if (!word(r,k,sizeof k)) return 0;
        unsigned t=u32(r);
        uint64_t num=1;
        int array=t==9;
        if (array) {t=u32(r);num=u64(r);}
        unsigned flag=!strcmp(k,"tokenizer.ggml.add_bos_token") ? 1u :
                      !strcmp(k,"tokenizer.ggml.add_space_prefix") ? 2u :
                      !strcmp(k,"tokenizer.ggml.add_eos_token") ? 4u :
                      !strcmp(k,"tokenizer.ggml.remove_extra_whitespaces") ? 8u : 0u;
        if (flag) {
            if (array || t!=7 || (flags_seen&flag)) return 0;
            flags_seen|=flag;
            const unsigned char *vflag=take(r,1);
            if (!vflag || *vflag>1) return 0;
            if (flag==1) m->add_bos=*vflag;
            else if (flag==2) m->add_space=*vflag;
            else if (flag==4) m->add_eos=*vflag;
            else if (*vflag) return 0; /* whitespace normalization unsupported */
        } else if (array && (!strcmp(k,"tokenizer.ggml.tokens") || !strcmp(k,"tokenizer.ggml.scores"))) {
            if (num<3 || num>524288 || (m->vocab && m->vocab!=num)) return 0;
            m->vocab=(unsigned)num;
            if (!strcmp(k,"tokenizer.ggml.tokens")) {
                if (got_words++ || t!=8) return 0;
                m->words=calloc(m->vocab,sizeof *m->words);
                if (!m->words) return 0;
                for (unsigned j=0;j<m->vocab;++j) {
                    uint64_t bytes=u64(r);
                    if (bytes>65535) return 0;
                    m->words[j].s=(const char *)take(r,bytes);
                    m->words[j].len=(unsigned)bytes;
                    if (bytes>m->max_piece) m->max_piece=(unsigned)bytes;
                    if (r->bad) return 0;
                }
            } else {
                if (got_scores++ || t!=6) return 0;
                scores=take(r,num*4);
                if (!scores) return 0;
            }
        } else if (array) {
            if (!skip(r,t,num)) return 0;
        } else if (!strcmp(k,"general.architecture") || !strcmp(k,"tokenizer.ggml.model")) {
            if (t!=8 || !word(r,v,sizeof v) || strcmp(v,"llama")) return 0;
            if (k[0]=='g') arch=1; else spm=1;
        } else if (!strncmp(k,"llama.rope.scaling.",19) || !strcmp(k,"llama.attention.sliding_window")) {
            return 0;
        } else if (t==4) {
            unsigned x=u32(r);
            if (!strcmp(k,"general.alignment")) *alignment=x;
            else if (!strcmp(k,"llama.context_length")) train=x;
            else if (!strcmp(k,"llama.embedding_length")) m->dim=x;
            else if (!strcmp(k,"llama.feed_forward_length")) m->ff=x;
            else if (!strcmp(k,"llama.block_count")) m->depth=x;
            else if (!strcmp(k,"llama.attention.head_count")) m->heads=x;
            else if (!strcmp(k,"llama.attention.head_count_kv")) {if (!x || x>256) return 0;m->kv=x;}
            else if (!strcmp(k,"llama.rope.dimension_count")) rope=x;
            else if (!strcmp(k,"tokenizer.ggml.bos_token_id")) m->bos=x;
            else if (!strcmp(k,"tokenizer.ggml.eos_token_id")) m->eos=x;
        } else if (t==6) {
            float x=f32(r);
            if (!strcmp(k,"llama.rope.freq_base")) m->base=x;
            else if (!strcmp(k,"llama.attention.layer_norm_rms_epsilon")) m->eps=x;
        } else if (!skip(r,t,1)) return 0;
        if (r->bad) return 0;
    }
    if (m->kv==UINT32_MAX) m->kv=m->heads; /* Standard multi-head attention. */
    if (!arch || !spm || !got_words || !scores || train<8 || !m->depth || m->depth>256 ||
        !m->dim || m->dim>16384 || !m->ff || m->ff>65536 || !m->heads || m->heads>256 ||
        m->dim%m->heads || !m->kv || m->heads%m->kv || m->bos>=m->vocab || m->eos>=m->vocab ||
        m->base<=0 || m->eps<=0 || !*alignment || *alignment>65536 || (*alignment&(*alignment-1))) return 0;
    m->width=m->dim/m->heads;
    if (m->width%2 || (rope && rope!=m->width)) return 0;
    m->kv_dim=m->width*m->kv;
    reader sr={scores,4u*m->vocab,0};
    for (unsigned i=0;i<m->vocab;++i) m->words[i].score=f32(&sr);
    return sr.bad ? 0 : (train>131072 ? 131072 : (int)train);
}
typedef struct {matrix *w;uint64_t off;} entry;
static matrix *lookup(lite *m,const char *s,unsigned *cols,unsigned *rows) {
    *cols=m->dim;*rows=m->vocab;
    if (!strcmp(s,"token_embd.weight")) return &m->embedding;
    if (!strcmp(s,"output.weight")) return &m->output;
    *rows=1;
    if (!strcmp(s,"output_norm.weight")) return &m->norm;
    if (strncmp(s,"blk.",4)) return NULL;
    char *end=NULL;
    unsigned long idx=strtoul(s+4,&end,10);
    if (idx>=m->depth || end==s+4 || *end!='.') return NULL;
    layer *b=&m->blocks[idx];
    s=end+1;
    if (!strcmp(s,"attn_norm.weight")) return &b->an;
    if (!strcmp(s,"ffn_norm.weight")) return &b->fn;
    *rows=m->dim;
    if (!strcmp(s,"attn_q.weight")) return &b->q;
    if (!strcmp(s,"attn_output.weight")) return &b->o;
    if (!strcmp(s,"ffn_down.weight")) {*cols=m->ff;return &b->down;}
    *rows=m->kv_dim;
    if (!strcmp(s,"attn_k.weight")) return &b->k;
    if (!strcmp(s,"attn_v.weight")) return &b->v;
    *rows=m->ff;
    if (!strcmp(s,"ffn_gate.weight")) return &b->gate;
    if (!strcmp(s,"ffn_up.weight")) return &b->up;
    return NULL;
}
int lite_read(lite *m,const char *path) {
    if (!map_file(m,path)) return 0;
    reader r={m->mapping,m->size,0};
    if (u32(&r)!=0x46554747 || u32(&r)!=3) return 0;
    uint64_t tensors=u64(&r),meta=u64(&r);
    if (meta>65536 || tensors>2307) return 0;
    unsigned alignment=32;
    int train=portrait(m,&r,(unsigned)meta,&alignment);
    if (!train || tensors<9*m->depth+2 || tensors>9*m->depth+3) return 0;
    m->blocks=calloc(m->depth,sizeof *m->blocks);
    if (!m->blocks) return 0;
    entry entries[2307];
    for (unsigned i=0;i<tensors;++i) {
        char name[256];
        unsigned cols,rows;
        if (!word(&r,name,sizeof name)) return 0;
        matrix *w=lookup(m,name,&cols,&rows);
        if (!w || w->rows || u32(&r)!=(rows==1 ? 1u : 2u) ||
            u64(&r)!=cols || (rows!=1 && u64(&r)!=rows)) return 0;
        unsigned type=u32(&r);
        int kblock=type==K8_Q4_K || type==K8_Q6_K;
        if (!kblock && type!=0 && type!=1 && type!=2 && type!=8) return 0;
        if (kblock && cols%256) return 0;
        if ((type>=2 && cols%32) || (rows==1 && type)) return 0;
        w->type=type;w->rows=rows;w->cols=cols;
        if (kblock) w->stride=cols/256*(type==K8_Q4_K?K8_K4_BYTES:K8_K6_BYTES);
        else w->stride=type==0 ? cols*4 : type==1 ? cols*2 : cols/32*(type==8?34:18);
        entries[i].w=w;entries[i].off=u64(&r);
    }
    if (!m->embedding.rows || !m->norm.rows || (!m->output.rows && tensors!=9*m->depth+2) ||
        (m->output.rows && tensors!=9*m->depth+3)) return 0;
    size_t pad=(alignment-((size_t)(r.p-m->mapping)%alignment))%alignment;
    if (r.bad || !take(&r,pad)) return 0;
    for (unsigned i=0;i<tensors;++i) {
        matrix *w=entries[i].w;
        uint64_t off=entries[i].off;
        if (off%alignment || off>r.left || w->stride*w->rows>r.left-off ||
            ((uintptr_t)(r.p+off)&3u)) return 0;
        w->p=r.p+off;
    }
    if (!m->output.rows) m->output=m->embedding;
    return train;
}
