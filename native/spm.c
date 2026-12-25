/* Classic llama SentencePiece BPE. A max heap resolves equal scores left first. */
#include "lite.h"
#include <stdio.h>
#define SPACE "\xe2\x96\x81"
static unsigned hash(const char *s,unsigned n) {
    unsigned v=2166136261u;
    while (n--) v=(v^(unsigned char)*s++)*16777619u;
    return v;
}
static int find(const lite *m,const char *s,unsigned n) {
    for (unsigned j=hash(s,n)&m->mask;m->table[j];j=(j+1)&m->mask) {
        unsigned id=m->table[j]-1;
        piece p=m->words[id];
        if (p.len==n && !memcmp(s,p.s,n)) return (int)id;
    }
    return -1;
}
int lite_vocab(lite *m) {
    unsigned size=1;
    while (size<2*m->vocab) size*=2;
    m->table=calloc(size,sizeof *m->table);
    if (!m->table) return 0;
    m->mask=size-1;
    for (unsigned id=0;id<m->vocab;++id) {
        piece p=m->words[id];
        if (!p.len) continue; /* Preserve reserved IDs without inserting empty pieces. */
        unsigned j=hash(p.s,p.len)&m->mask;
        while (m->table[j]) j=(j+1)&m->mask;
        m->table[j]=id+1;
    }
    for (unsigned i=0;i<256;++i) {
        char s[7];
        snprintf(s,sizeof s,"<0x%02X>",i);
        m->bytes[i]=find(m,s,6);
        if (m->bytes[i]<0) return 0;
    }
    return 1;
}
typedef struct {unsigned start,prev,next;} symbol;
typedef struct {unsigned left,right,end;float score;} pair;
static int higher(pair a,pair b) {
    return a.score>b.score || (a.score==b.score && a.left<b.left);
}
static void offer(lite *m,const char *s,symbol *a,unsigned i,unsigned count,pair *heap,unsigned *len) {
    if (i>=count || a[i].next>=count) return;
    unsigned right=a[i].next,end=a[right].next;
    unsigned bytes=a[end].start-a[i].start;
    if (bytes>65535) return;
    int id=find(m,s+a[i].start,bytes);
    if (id<0) return;
    pair item={i,right,end,m->words[id].score};
    unsigned k=++*len;
    while (k>1 && higher(item,heap[k/2])) {heap[k]=heap[k/2];k/=2;}
    heap[k]=item;
}
static pair pop(pair *heap,unsigned *len) {
    pair first=heap[1],last=heap[(*len)--];
    unsigned i=1;
    while (2*i<=*len) {
        unsigned j=2*i;
        if (j<*len && higher(heap[j+1],heap[j])) ++j;
        if (!higher(heap[j],last)) break;
        heap[i]=heap[j];i=j;
    }
    heap[i]=last;
    return first;
}
/* Every successful token covers at most the longest vocabulary piece in
   normalized bytes (fallback covers one byte). Normalization never shrinks
   the raw input, so more than context * longest bytes cannot fit. Keep the
   ABI input ceiling as a second bound, including for unlimited engines. */
static uint64_t tokenizer_bound(const lite *m,unsigned context) {
    if (!context) return 1048576;
    unsigned longest=m->max_piece ? m->max_piece : 1;
    uint64_t bytes=(uint64_t)context*longest;
    return bytes<1048576 ? bytes : 1048576;
}
uint64_t lite_tokenizer_peak(const lite *m,unsigned context) {
    const uint64_t bytes=tokenizer_bound(m,context);
    return (bytes+1)*3+(bytes+2)*sizeof(symbol)+(2*bytes+4)*sizeof(pair);
}
int engine_tokens(k8n_engine *e,const char *in,int chat,int32_t *ids,uint32_t cap,uint32_t *n) {
    if (chat) return K8N_MODEL;
    lite *m=e->state;
    unsigned bytes=(unsigned)strlen(in);
    if (e->limited) {
        if (cap>e->info.context) cap=e->info.context;
        if (bytes>tokenizer_bound(m,cap)) return K8N_CONTEXT;
    }
    char *s=malloc((bytes+1)*3u);
    symbol *a=malloc((bytes+2)*sizeof *a);
    pair *heap=malloc((2*bytes+4)*sizeof *heap);
    int rc=K8N_BACKEND;
    if (!s || !a || !heap) goto done;
    unsigned count=0,size=0,len=0;
    for (unsigned i=m->add_space ? 0u : 1u;i<=bytes;) {
        a[count]=(symbol){size,count-1,count+1};
        ++count;
        if (!i || in[i-1]==' ') {memcpy(s+size,SPACE,3);size+=3;++i;}
        else {
            unsigned char b=(unsigned char)in[i-1];
            unsigned k=b<192 ? 1 : b<224 ? 2 : b<240 ? 3 : 4;
            if (i+k>bytes+1) k=1;
            memcpy(s+size,in+i-1,k);
            size+=k;i+=k;
        }
    }
    a[count]=(symbol){size,count-1,count};
    for (unsigned i=0;i<count;++i) offer(m,s,a,i,count,heap,&len);
    while (len) {
        pair p=pop(heap,&len);
        if (a[p.left].next!=p.right || a[p.right].next!=p.end) continue;
        a[p.left].next=p.end;
        a[p.end].prev=p.left;
        a[p.right].next=UINT32_MAX;
        offer(m,s,a,a[p.left].prev,count,heap,&len);
        offer(m,s,a,p.left,count,heap,&len);
    }
    rc=K8N_CONTEXT;
    unsigned used=0;
    if (m->add_bos) ids[used++]=(int32_t)m->bos;
    for (unsigned i=0;i<count;i=a[i].next) {
        unsigned k=a[a[i].next].start-a[i].start;
        const char *p=s+a[i].start;
        int id=find(m,p,k);
        if (id>=0) {
            if (used>=cap) goto done;
            ids[used++]=id;
        } else {
            if (k>cap-used) goto done;
            for (unsigned j=0;j<k;++j) ids[used++]=m->bytes[(unsigned char)p[j]];
        }
    }
    if (m->add_eos) {
        if (used>=cap) goto done;
        ids[used++]=(int32_t)m->eos;
    }
    *n=used;rc=0;
done:
    free(heap);free(a);free(s);
    return rc;
}
int engine_end(k8n_engine *e,int32_t token) {
    return (unsigned)token==((lite *)e->state)->eos;
}
int engine_emit(k8n_engine *e,int32_t token,k8n_emit emit,void *user) {
    lite *m=e->state;
    piece p=m->words[token];
    char small[256],*buf=p.len<=sizeof small ? small : malloc(p.len);
    if (!buf) return K8N_BACKEND;
    unsigned n=0;
    if (p.len==6 && !memcmp(p.s,"<0x",3)) {
        for (unsigned j=0;j<256;++j) if (m->bytes[j]==token) {buf[n++]=(char)j;break;}
    }
    if (!n && (unsigned)token!=m->bos) {
        for (unsigned i=0;i<p.len;) {
            if (i+3<=p.len && !memcmp(p.s+i,SPACE,3)) {buf[n++]=' ';i+=3;}
            else buf[n++]=p.s[i++];
        }
    }
    int rc=emit(user,token,n ? buf : "",n);
    if (buf!=small) free(buf);
    return rc ? K8N_CANCELLED : 0;
}
