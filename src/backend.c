/* C17 llama-server transport. One private loopback endpoint, per-call
   handles, bounded SSE lines and callback-based cancellation. */
#include "k8_live.h"
#include <cJSON.h>
#include "json_text.h"
#include <curl/curl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>

#define FIELD cJSON_GetObjectItemCaseSensitive
#define CAP (4u*1024u*1024u)
/* Bound each SSE line, emitted text and total wire bytes independently. */
#define STREAM_CAP (128u*1024u*1024u)
typedef struct {
    const k8_endpoint *ep;
    k8_emit_fn emit;
    k8_usage *usage;
    size_t used, total, emitted;
    unsigned limit;
    int error, final;
    char data[CAP+1];
} transfer;

unsigned k8_live_abi(void) { return 1; }
int k8_live_init(void) { return curl_global_init(CURL_GLOBAL_DEFAULT)==CURLE_OK ? 0 : K8_TRANSPORT; }
void k8_live_shutdown(void) { curl_global_cleanup(); }

static int integer(cJSON *v, int max) {
    double d=cJSON_GetNumberValue(v);
    return d>=0 && d<=max && (int)d==d ? (int)d : -1;
}
static unsigned millis(cJSON *v) {
    double d=cJSON_GetNumberValue(v);
    return d>0 && d<=86400000 ? (unsigned)(d+0.5) : 0;
}
static cJSON *parse(const char *s) {
    return k8_json_has_nul(s) ? NULL : cJSON_ParseWithOpts(s,NULL,1);
}
static int event(transfer *t, cJSON *v) {
    if (!v || FIELD(v,"error") || t->final) return K8_PROTOCOL;
    cJSON *stop=FIELD(v,"stop");
    const char *part=cJSON_GetStringValue(FIELD(v,"content"));
    if (!part || !cJSON_IsBool(stop)) return K8_PROTOCOL;
    if (cJSON_IsTrue(stop)) {
        const char *reason=cJSON_GetStringValue(FIELD(v,"stop_type"));
        int n=integer(FIELD(v,"tokens_predicted"),(int)t->limit);
        if (!reason || n<0 || !cJSON_IsFalse(FIELD(v,"truncated"))) return K8_PROTOCOL;
        k8_usage *u=t->usage;
        if (!strcmp(reason,"eos")) u->stop=K8_EOS;
        else if (!strcmp(reason,"word")) u->stop=K8_WORD;
        else if (!strcmp(reason,"limit")) u->stop=K8_LIMIT;
        else return K8_PROTOCOL;
        u->predicted=(unsigned)n;
        cJSON *time=FIELD(v,"timings");
        u->fresh=integer(FIELD(time,"prompt_n"),K8_TOKENS);
        u->prefill_ms=millis(FIELD(time,"prompt_ms"));
        u->decode_ms=millis(FIELD(time,"predicted_ms"));
        t->final=1;
    }
    size_t bytes=strlen(part);
    if (bytes>CAP-t->emitted) return K8_PROTOCOL;
    t->emitted+=bytes;
    if (bytes && t->emit(t->ep->user,part,bytes)) return K8_CANCELLED;
    return K8_OK;
}
static int line(transfer *t) {
    if (t->used && t->data[t->used-1]=='\r') --t->used;
    t->data[t->used]=0;
    t->used=0;
    if (!t->data[0] || t->data[0]==':') return K8_OK;
    if (strncmp(t->data,"data:",5)) return K8_PROTOCOL;
    char *s=t->data+5;
    while (*s==' ') ++s;
    if (!strcmp(s,"[DONE]")) return t->final ? K8_OK : K8_PROTOCOL;
    cJSON *v=parse(s);
    int rc=event(t,v);
    cJSON_Delete(v);
    return rc;
}
static size_t receive(char *s,size_t size,size_t count,void *arg) {
    transfer *t=arg;
    size_t budget=t->emit ? STREAM_CAP : CAP;
    if (size && count>(budget-t->total)/size) {t->error=K8_PROTOCOL; return 0;}
    size_t n=size*count;
    t->total+=n;
    if (memchr(s,0,n)) {t->error=K8_PROTOCOL; return 0;}
    if (!t->emit) {
        memcpy(t->data+t->used,s,n);
        t->used+=n;
    } else for (size_t i=0;i<n;++i) {
        if (s[i]!='\n') {
            if (t->used==CAP) {t->error=K8_PROTOCOL;return 0;}
            t->data[t->used++]=s[i];
        }
        else if ((t->error=line(t))!=0) return 0;
    }
    return n;
}
static int progress(void *arg,curl_off_t a,curl_off_t b,curl_off_t c,curl_off_t d) {
    (void)a; (void)b; (void)c; (void)d;
    transfer *t=arg;
    if (t->ep->poll && t->ep->poll(t->ep->user)) {
        t->error=K8_CANCELLED;
        return 1;
    }
    return 0;
}
static int request(const k8_endpoint *ep,const char *path,const char *body,
                   cJSON **response,k8_emit_fn emit,k8_usage *usage,unsigned limit) {
    if (!ep || !ep->port || ep->port>65535 || !ep->timeout_ms ||
        ep->timeout_ms>3600000 || (body && strlen(body)>CAP)) return K8_ARGUMENT;
    transfer *t=calloc(1,sizeof *t);
    if (!t) return K8_MEMORY;
    t->ep=ep; t->emit=emit; t->usage=usage; t->limit=limit;
    CURL *h=curl_easy_init();
    struct curl_slist *hdr=curl_slist_append(NULL,"Content-Type: application/json");
    int rc=K8_TRANSPORT;
    if (!h || !hdr) goto cleanup;
    char url[96];
    snprintf(url,sizeof url,"http://127.0.0.1:%u/%s",ep->port,path);
#define OPT(k,v) do { if (curl_easy_setopt(h,CURLOPT_##k,v)!=CURLE_OK) goto cleanup; } while (0)
    OPT(URL,url); OPT(PROXY,""); OPT(FOLLOWLOCATION,0L);
    OPT(FAILONERROR,1L); OPT(NOSIGNAL,1L); OPT(HTTPHEADER,hdr);
    OPT(CONNECTTIMEOUT_MS,3000L); OPT(TIMEOUT_MS,(long)ep->timeout_ms);
    OPT(WRITEFUNCTION,receive); OPT(WRITEDATA,t);
    OPT(NOPROGRESS,0L); OPT(XFERINFOFUNCTION,progress); OPT(XFERINFODATA,t);
    if (body) OPT(POSTFIELDS,body);
#undef OPT
    CURLcode ec=curl_easy_perform(h);
    long status=0;
    if (t->error) {rc=t->error; goto cleanup;}
    if (ec==CURLE_OPERATION_TIMEDOUT) {rc=K8_TIMED_OUT; goto cleanup;}
    if (ec!=CURLE_OK || curl_easy_getinfo(h,CURLINFO_RESPONSE_CODE,&status)!=CURLE_OK ||
        status!=200) goto cleanup;
    if (emit) {
        rc=t->used ? line(t) : K8_OK;
        if (!rc && !t->final) rc=K8_PROTOCOL;
    } else {
        t->data[t->used]=0;
        *response=parse(t->data);
        rc=*response ? K8_OK : K8_PROTOCOL;
    }
cleanup:
    if (h) curl_easy_cleanup(h);
    curl_slist_free_all(hdr);
    free(t);
    return rc;
}
int k8_properties(const k8_endpoint *ep,k8_props *props) {
    if (!props) return K8_ARGUMENT;
    cJSON *v=NULL;
    int rc=request(ep,"props",NULL,&v,NULL,NULL,0);
    if (rc) return rc;
    int slots=integer(FIELD(v,"total_slots"),1024);
    int ctx=integer(FIELD(FIELD(v,"default_generation_settings"),"n_ctx"),INT_MAX);
    cJSON_Delete(v);
    if (slots<1 || ctx<3) return K8_PROTOCOL;
    props->slots=(unsigned)slots;
    props->context=ctx>K8_TOKENS ? K8_TOKENS : (unsigned)ctx;
    return K8_OK;
}
int k8_prepare(const k8_endpoint *ep,const char *messages,int *out,
               unsigned capacity,unsigned *length) {
    if (!messages || !out || !length || !capacity || capacity>K8_TOKENS ||
        strlen(messages)>CAP/2) return K8_ARGUMENT;
    *length=0;
    cJSON *arr=parse(messages), *obj=cJSON_CreateObject(), *v=NULL;
    if (!cJSON_IsArray(arr) || !arr->child || !obj || !cJSON_AddItemToObject(obj,"messages",arr)) {
        cJSON_Delete(arr); cJSON_Delete(obj); return K8_ARGUMENT;
    }
    char *body=cJSON_PrintUnformatted(obj);
    cJSON_Delete(obj);
    if (!body) return K8_MEMORY;
    int rc=request(ep,"apply-template",body,&v,NULL,NULL,0);
    cJSON_free(body);
    if (rc) return rc;
    const char *prompt=cJSON_GetStringValue(FIELD(v,"prompt"));
    if (!prompt || !*prompt) {cJSON_Delete(v); return K8_PROTOCOL;}
    obj=cJSON_CreateObject();
    if (!obj || !cJSON_AddStringToObject(obj,"content",prompt) ||
        !cJSON_AddBoolToObject(obj,"add_special",0) || !cJSON_AddBoolToObject(obj,"parse_special",1)) {
        cJSON_Delete(v); cJSON_Delete(obj); return K8_MEMORY;
    }
    cJSON_Delete(v); v=NULL;
    body=cJSON_PrintUnformatted(obj);
    cJSON_Delete(obj);
    if (!body) return K8_MEMORY;
    rc=request(ep,"tokenize",body,&v,NULL,NULL,0);
    cJSON_free(body);
    if (rc) return rc;
    arr=FIELD(v,"tokens");
    unsigned n=0;
    if (!cJSON_IsArray(arr) || !arr->child) rc=K8_PROTOCOL;
    else for (cJSON *item=arr->child;item;item=item->next) {
        if (n>=capacity) {rc=K8_CONTEXT;break;}
        int token=integer(item,INT_MAX);
        if (token<0) {rc=K8_PROTOCOL;break;}
        out[n++]=token;
    }
    cJSON_Delete(v);
    if (!rc) *length=n;
    return rc;
}
int k8_generate(const k8_endpoint *ep,const k8_job *job,unsigned slot,
                unsigned temp,unsigned seed,k8_emit_fn emit,k8_usage *usage) {
    if (!usage || !emit || !job || !job->tokens || !job->length || !job->output ||
        (uint64_t)job->length+job->output>=K8_TOKENS || temp>2000 || slot>1023)
        return K8_ARGUMENT;
    for (unsigned i=0;i<job->length;++i) if (job->tokens[i]<0) return K8_ARGUMENT;
    memset(usage,0,sizeof *usage);
    usage->fresh=-1;
    cJSON *obj=cJSON_CreateObject(), *arr=cJSON_CreateIntArray(job->tokens,(int)job->length);
    if (!obj || !arr || !cJSON_AddItemToObject(obj,"prompt",arr)) {
        cJSON_Delete(obj); cJSON_Delete(arr); return K8_MEMORY;
    }
    if (!cJSON_AddNumberToObject(obj,"id_slot",slot) ||
        !cJSON_AddNumberToObject(obj,"temperature",(double)temp/1000) ||
        !cJSON_AddNumberToObject(obj,"seed",seed) ||
        !cJSON_AddNumberToObject(obj,"n_predict",job->output) ||
        !cJSON_AddBoolToObject(obj,"stream",1) || !cJSON_AddBoolToObject(obj,"cache_prompt",1)) {
        cJSON_Delete(obj); return K8_MEMORY;
    }
    char *body=cJSON_PrintUnformatted(obj);
    cJSON_Delete(obj);
    if (!body) return K8_MEMORY;
    int rc=request(ep,"completion",body,NULL,emit,usage,job->output);
    cJSON_free(body);
    return rc;
}
