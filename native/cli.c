#include "internal.h"
#include <stdio.h>
#include <stdlib.h>
#include <signal.h>
#include <string.h>
#include <inttypes.h>
#include <errno.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

static volatile sig_atomic_t stopped;
static void interrupt(int sig) { (void)sig; stopped=1; }
static int poll(void *user) { (void)user; return stopped!=0; }
static int output(void *user,int32_t token,const char *s,uint32_t n) {
    if (*(int *)user) printf("%" PRId32 " ",token);
    else if (fwrite(s,1,n,stdout)!=n) return 1;
    return fflush(stdout)!=0;
}
static unsigned number(const char *s) {
    char *end=NULL;
    errno=0;
    unsigned long n=strtoul(s,&end,10);
    if (!*s || *s=='-' || *end || errno || n>1048576) return UINT32_MAX;
    return (unsigned)n;
}
static int usage(void) {
    fputs("Usage: k8native|k8lite MODEL.gguf [options] [PROMPT ...]\n"
          "  --ctx N --tokens N --threads N --gpu-layers N|auto --draft 0..8\n"
          "  --kv auto|full|q8|q4|q4-raw --kv-mib N --chat|--chatml --ids --cold --tune\n"
          "  Lite only: --plan --ram-mib N --vram-mib N (0 = uncapped)\n"
          "  -- ends options. Without prompts, read one independent prompt per line.\n",stderr);
    return 2;
}
typedef struct {int32_t ids[32];unsigned n;} sample;
static int collect(void *user,int32_t token,const char *s,uint32_t n) {
    (void)s;(void)n;
    sample *a=user;
    a->ids[a->n++]=token;
    return 0;
}
static int tune(k8n_engine *e,const int32_t *ids,unsigned n,unsigned limit) {
    if ((uint64_t)n+limit>=e->info.context) return K8N_CONTEXT;
    unsigned m=limit<32 ? limit : 32;
    sample base={0};
    uint64_t times[2]={0};
    int comparable=1;
    /* Warm up once, then interleave orders to reduce startup bias. */
    unsigned trials[]={0,0,1,1,0};
    for (unsigned r=0;r<5;++r) {
        k8n_stats s={0};
        s.size=sizeof s;
        sample a={0};
        e->cfg.draft=trials[r]?4:0;
        k8n_reset(e);
        int rc=k8n_generate(e,ids,n,m,collect,poll,&a,&s);
        if (rc) return rc;
        if (!r) base=a;
        else {
            if (a.n!=base.n || memcmp(a.ids,base.ids,a.n*sizeof(int32_t))) comparable=0;
            times[trials[r]]+=s.total_us;
        }
    }
    e->cfg.draft=comparable && times[1]*100<times[0]*95 ? 4 : 0;
    fprintf(stderr,"{\"tuned_draft\":%u,\"baseline_us\":%" PRIu64
            ",\"candidate_us\":%" PRIu64 ",\"same_ids\":%d}\n",
            e->cfg.draft,times[0],times[1],comparable);
    k8n_reset(e);
    return 0;
}
static void print_plan(FILE *dest,const k8n_memory *p,int rc) {
    const char *status=p->gpu_status==K8N_GPU_AVAILABLE?"available":
        p->gpu_status==K8N_GPU_UNAVAILABLE?"not-verified":
        p->gpu_status==K8N_GPU_NOT_BUILT?"not-built":"not-requested";
    fprintf(dest,"{\"plan\":true,\"admitted\":%s,\"rc\":%d,"
        "\"ctx\":%u,\"kv\":%u,\"threads\":%u,\"gpu_layers\":%u,"
        "\"gpu_status\":\"%s\",\"gpu_cc_major\":%u,\"gpu_cc_minor\":%u,"
        "\"model_bytes\":%" PRIu64 ",\"kv_bytes\":%" PRIu64 ",\"host_aux_bytes\":%" PRIu64 ","
        "\"tokenizer_peak_bytes\":%" PRIu64 ",\"host_required_bytes\":%" PRIu64 ","
        "\"gpu_weight_bytes\":%" PRIu64 ",\"gpu_scratch_bytes\":%" PRIu64 ","
        "\"gpu_required_bytes\":%" PRIu64 ",\"gpu_free_bytes\":%" PRIu64 "}\n",
        rc?"false":"true",rc,p->context,p->kv,p->threads,p->gpu_layers,status,
        p->gpu_major,p->gpu_minor,p->model_bytes,p->kv_bytes,p->host_aux_bytes,
        p->tokenizer_peak_bytes,p->host_required_bytes,p->gpu_weight_bytes,p->gpu_scratch_bytes,
        p->gpu_required_bytes,p->gpu_free_bytes);
}
/* One complete UTF-8 prompt per line. Reject a binary NUL, an embedded
   carriage return or a line beyond the tokenizer's raw-byte ceiling instead
   of silently submitting a prefix. Grow only when stdin is actually used. */
static int read_prompt(char **line,size_t *capacity,size_t *length,int *done) {
    const size_t max=1048576;
    *length=0;
    *done=0;
    int c;
    while ((c=fgetc(stdin))!=EOF && c!='\n') {
        if (c=='\r') {
            c=fgetc(stdin);
            if (c!='\n') return K8N_INVALID;
            break;
        }
        if (!c || *length==max) return K8N_INVALID;
        if (*length+1>=*capacity) {
            size_t next=*capacity ? *capacity*2 : 4096;
            if (next>max+1) next=max+1;
            char *grown=realloc(*line,next);
            if (!grown) return K8N_BACKEND;
            *line=grown;
            *capacity=next;
        }
        (*line)[(*length)++]=(char)c;
    }
    if (c==EOF && ferror(stdin)) return K8N_INVALID;
    if (*length) (*line)[*length]=0;
    else if (c==EOF) *done=1;
    return 0;
}
static int run_cli(int argc,char **argv) {
    if (argc<2) return usage();
    k8n_config cfg={sizeof(k8n_config),4096,0,0,K8N_AUTO,0,0};
    k8n_limits limits={sizeof limits,0,0};
    k8n_memory memory={0};
    memory.size=sizeof memory;
    unsigned limit=64;
    int plan=0,limited=0;
    int i=2,chat=0,as_ids=0,cold=0,calibrate=0;
    for (;i<argc && argv[i][0]=='-';++i) {
        const char *opt=argv[i];
        if (!strcmp(opt,"--")) {++i;break;}
        if (!strcmp(opt,"--plan")) {plan=1;continue;}
        if (!strcmp(opt,"--chat")) {chat=1;continue;}
        if (!strcmp(opt,"--chatml")) {chat=2;continue;}
        if (!strcmp(opt,"--ids")) {as_ids=1;continue;}
        if (!strcmp(opt,"--cold")) {cold=1;continue;}
        if (!strcmp(opt,"--tune")) {calibrate=1;continue;}
        if (++i>=argc) return usage();
        const char *arg=argv[i];
        if (!strcmp(opt,"--kv")) {
            if (!strcmp(arg,"full")) cfg.kv=K8N_FULL;
            else if (!strcmp(arg,"q8")) cfg.kv=K8N_Q8;
            else if (!strcmp(arg,"q4")) cfg.kv=K8N_Q4;
            else if (!strcmp(arg,"q4-raw")) cfg.kv=K8N_Q4_RAW;
            else if (!strcmp(arg,"auto")) cfg.kv=K8N_AUTO;
            else return usage();
            continue;
        }
        if (!strcmp(opt,"--gpu-layers") && !strcmp(arg,"auto")) {
            cfg.gpu_layers=K8N_GPU_LAYERS_AUTO;limited=1;continue;
        }
        unsigned val=number(arg);
        if (val==UINT32_MAX) return usage();
        if (!strcmp(opt,"--ctx")) cfg.context=val;
        else if (!strcmp(opt,"--tokens")) limit=val;
        else if (!strcmp(opt,"--threads")) cfg.threads=val;
        else if (!strcmp(opt,"--gpu-layers")) cfg.gpu_layers=val;
        else if (!strcmp(opt,"--kv-mib")) cfg.kv_mib=val;
        else if (!strcmp(opt,"--draft")) cfg.draft=val;
        else if (!strcmp(opt,"--ram-mib")) {limits.ram_bytes=(uint64_t)val<<20;limited=1;}
        else if (!strcmp(opt,"--vram-mib")) {limits.vram_bytes=(uint64_t)val<<20;limited=1;}
        else return usage();
    }
    if (!limit || limit>131072 || (plan && i!=argc)) return usage();
#ifdef _WIN32
    _setmode(_fileno(stdout),_O_BINARY);
    if (i==argc) _setmode(_fileno(stdin),_O_BINARY);
#endif
    signal(SIGINT,interrupt);
    k8n_engine *e=NULL;
    if (plan) {
        int rc=k8n_plan(argv[1],&cfg,&limits,&memory);
        print_plan(stdout,&memory,rc);
        return rc;
    }
    int rc=limited ? k8n_open_limited(argv[1],&cfg,&limits,&memory,&e) : k8n_open(argv[1],&cfg,&e);
    if (limited) print_plan(stderr,&memory,rc);
    if (rc) {fprintf(stderr,"Kern8 open failed (%d)\n",rc);return rc;}
    k8n_info info;
    k8n_describe(e,&info);
    const char *policy=info.kv==K8N_Q4 && strcmp(info.backend,"libllama") ? "q4-window" :
        info.kv==K8N_Q4_RAW ? "q4-raw" : info.kv==K8N_Q4 ? "q4" : info.kv==K8N_Q8 ? "q8" : "full";
    fprintf(stderr,"{\"kv_policy\":\"%s\",\"threads\":%u,\"backend\":\"%s\",\"ctx\":%u,\"vocab\":%u,\"kv\":%u,\"kv_bytes\":%" PRIu64 "}\n",
            policy,e->cfg.threads,info.backend,info.context,info.vocab,info.kv,info.kv_bytes);
    int32_t *ids=malloc(info.context*sizeof *ids);
    char *line=NULL;
    size_t capacity=0;
    int from_stdin=i==argc;
    if (!ids) rc=K8N_BACKEND;
    while (!rc && !stopped && (from_stdin || i<argc)) {
        const char *s;
        if (from_stdin) {
            size_t length;
            int done;
            rc=read_prompt(&line,&capacity,&length,&done);
            if (rc || done) break;
            if (!length) continue;
            s=line;
        } else s=argv[i++];
        unsigned n=0;
        rc=k8n_tokenize(e,s,chat,ids,info.context,&n);
        if (rc) break;
        if (cold) k8n_reset(e);
        if (calibrate) {
            rc=tune(e,ids,n,limit);
            calibrate=0;
            if (rc) break;
        }
        k8n_stats st={0};
        st.size=sizeof st;
        rc=k8n_generate(e,ids,n,limit,output,poll,&as_ids,&st);
        putchar('\n');fflush(stdout);
        fprintf(stderr,"{\"prompt\":%u,\"reused\":%u,\"generated\":%u,\"eos\":%u,"
                "\"proposed\":%u,\"accepted\":%u,\"passes\":%u,\"first_us\":%" PRIu64
                ",\"total_us\":%" PRIu64 ",\"rc\":%d}\n",st.prompt,st.reused,st.generated,
                st.eos,st.proposed,st.accepted,st.passes,st.first_us,st.total_us,rc);
    }
    free(ids);free(line);k8n_close(e);
    if (rc) fprintf(stderr,"Kern8 generation failed (%d)\n",rc);
    return stopped ? 130 : rc;
}

#if defined(_WIN32) && defined(_MSC_VER)
#include <windows.h>
int wmain(int argc,wchar_t **args) {
    char **argv=calloc((size_t)argc+1,sizeof *argv);
    if (!argv) return K8N_BACKEND;
    int rc=K8N_INVALID;
    for (int i=0;i<argc;++i) {
        int n=WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,args[i],-1,NULL,0,NULL,NULL);
        if (!n) goto done;
        argv[i]=malloc((size_t)n);
        if (!argv[i] || !WideCharToMultiByte(CP_UTF8,WC_ERR_INVALID_CHARS,args[i],-1,argv[i],n,NULL,NULL))
            goto done;
    }
    rc=run_cli(argc,argv);
done:
    for (int i=0;i<argc;++i) free(argv[i]);
    free(argv);
    return rc;
}
#else
int main(int argc,char **argv) { return run_cli(argc,argv); }
#endif
