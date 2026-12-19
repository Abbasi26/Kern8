/* One private llama-server, no external hosts or redirects.
   Newline-delimited JSON on stdout. All prompts are prepared before generation. */
#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include "k8_queue.h"
#include <curl/curl.h>
#include <cJSON.h>
#include "json_text.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <inttypes.h>
#include <limits.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <time.h>
#endif

#define LIMIT (4u*1024u*1024u)
#define MAXTOK 32768
#define field cJSON_GetObjectItemCaseSensitive
#define string cJSON_GetStringValue
static char reply[LIMIT+1], body[LIMIT+1];
static size_t used;
static long port;
static CURL *http;
static struct curl_slist *headers;
static int ids[K8_MAX][MAXTOK];
static const char *policies[]={"fifo","prefix","optimal","robust","edf_prefix"};

static void fail(const char *msg) {
    fprintf(stderr,"Kern8: %s\n",msg);
    exit(2);
}
static uint64_t clock_ms(void) {
#ifdef _WIN32
    return GetTickCount64();
#else
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC,&t)) fail("clock");
    return (uint64_t)t.tv_sec*1000u+(uint64_t)t.tv_nsec/1000000u;
#endif
}
static uint32_t number(cJSON *v,unsigned lo,unsigned hi) {
    double d=cJSON_GetNumberValue(v);
    if (!(d>=lo && d<=hi) || (uint32_t)d!=d) fail("missing or invalid numeric field");
    return (uint32_t)d;
}
static cJSON *parse(const char *buf) {
    if (k8_json_has_nul(buf)) fail("embedded null not supported");
    cJSON *v=cJSON_ParseWithOpts(buf,NULL,1);
    if (!v) fail("invalid JSON");
    return v;
}
static char *encode(cJSON *v) {
    if (!v) fail("allocation");
    char *s=cJSON_PrintUnformatted(v);
    cJSON_Delete(v);
    if (!s) fail("JSON encoding");
    return s;
}
static void check_size(int n) {
    if (n<0 || (size_t)n>=sizeof body) fail("request too large");
}
static size_t sink(char *p,size_t size,size_t n,void *ctx) {
    (void)ctx;
    if (size && n>(LIMIT-used)/size) return 0;
    size_t len=size*n;
    memcpy(reply+used,p,len);
    used+=len;
    return len;
}
#define SET(k,v) do { if (curl_easy_setopt(http,k,v)!=CURLE_OK) fail("curl option"); } while(0)
static cJSON *call(const char *route, int post) {
    char url[128];
    snprintf(url,sizeof url,"http://127.0.0.1:%ld/%s",port,route);
    used=0;
    SET(CURLOPT_URL,url);
    if (post) { SET(CURLOPT_POSTFIELDS,body); }
    else { SET(CURLOPT_HTTPGET,1L); }
    CURLcode ec=curl_easy_perform(http);
    long status=0;
    if (ec!=CURLE_OK || curl_easy_getinfo(http,CURLINFO_RESPONSE_CODE,&status)!=CURLE_OK ||
        status!=200 || memchr(reply,0,used)) {
        fprintf(stderr,"/%s HTTP %ld curl %d\n",route,status,(int)ec);
        fail("local request failed; no automatic retry");
    }
    reply[used]=0;
    return parse(reply);
}
static cJSON *load(const char *path) {
    FILE *f=fopen(path,"rb");
    if (!f) fail("cannot read batch");
    size_t n=fread(reply,1,sizeof reply,f);
    if (n>LIMIT || ferror(f) || memchr(reply,0,n)) fail("invalid batch size or binary data");
    fclose(f);
    reply[n]=0;
    const char *json=reply;
    if (n>=3 && !memcmp(reply,"\xef\xbb\xbf",3)) json+=3;
    return parse(json);
}
static void validate_batch(k8_batch *b,cJSON *cfg) {
    b->prefill_tps=number(field(cfg,"prefill_tps"),1,10000000);
    b->decode_tps=number(field(cfg,"decode_tps"),1,10000000);
    b->overhead_ms=number(field(cfg,"overhead_ms"),0,60000);
    b->reuse_pct=number(field(cfg,"reuse_pct"),0,100);
    cJSON *jobs=field(cfg,"jobs");
    if (!cJSON_IsArray(jobs)) fail("jobs must be an array");
    b->count=(unsigned)cJSON_GetArraySize(jobs);
    if (!b->count || b->count>K8_MAX) fail("expected 1..9 jobs");
    for (unsigned i=0;i<b->count;i++) {
        cJSON *j=cJSON_GetArrayItem(jobs,(int)i);
        k8_job *job=&b->job[i];
        job->weight=number(field(j,"weight"),1,1000);
        job->output=number(field(j,"output"),1,MAXTOK);
        job->due_ms=number(field(j,"due_ms"),0,UINT32_MAX);
        const char *prompt=string(field(j,"prompt"));
        if (!prompt || !*prompt) fail("missing prompt");
    }
}
static void prepare(k8_batch *b,cJSON *cfg) {
    cJSON *props=call("props",0);
    if (number(field(props,"total_slots"),1,1024)!=1) fail("start dedicated server with -np 1");
    b->context=number(field(field(props,"default_generation_settings"),"n_ctx"),2,1048576);
    if (b->context>MAXTOK) b->context=MAXTOK;
    cJSON_Delete(props);
    cJSON *jobs=field(cfg,"jobs");
    for (unsigned i=0;i<b->count;i++) {
        k8_job *job=&b->job[i];
        const char *prompt=string(field(cJSON_GetArrayItem(jobs,(int)i),"prompt"));
        char *q=encode(cJSON_CreateString(prompt));
        check_size(snprintf(body,sizeof body,
            "{\"messages\":[{\"role\":\"user\",\"content\":%s}]}",q));
        cJSON_free(q);
        cJSON *tpl=call("apply-template",1);
        const char *rendered=string(field(tpl,"prompt"));
        if (!rendered || !*rendered) fail("missing rendered prompt");
        q=encode(cJSON_CreateString(rendered));
        cJSON_Delete(tpl);
        check_size(snprintf(body,sizeof body,
            "{\"content\":%s,\"add_special\":false,\"parse_special\":true}",q));
        cJSON_free(q);
        cJSON *t=call("tokenize",1);
        cJSON *arr=field(t,"tokens");
        if (!cJSON_IsArray(arr)) fail("invalid tokenizer response");
        job->length=(uint32_t)cJSON_GetArraySize(arr);
        if (!job->length || job->length+job->output>=b->context) {
            fprintf(stderr,"Job %u: %u + %u + 1 > %u or empty prompt\n",i+1,job->length,job->output,b->context);
            fail("context rejected before generation");
        }
        unsigned k=0;
        for (cJSON *v=arr->child;v;v=v->next) ids[i][k++]=(int)number(v,0,INT_MAX);
        job->tokens=ids[i];
        cJSON_Delete(t);
    }
}
static void compare(const k8_batch *b) {
    for (int p=0;p<=K8_EDF_PREFIX;p++) {
        k8_result_queue r;
        if (k8_schedule(b,0,K8_COLD,0,p,&r)) fail("invalid batch");
        printf("{\"event\":\"estimate\",\"policy\":\"%s\",\"context\":%u,\"prefill\":%u,"
               "\"on_time\":%u,\"points\":%u,\"cold_on_time\":%u,\"cold_points\":%u,\"finish_ms\":%" PRIu64 ",\"order\":[",
               policies[p],b->context,r.prefill,r.on_time,r.points,r.cold_on_time,r.cold_points,r.finish_ms);
        for (unsigned i=0;i<r.count;i++) printf("%s%u",i?",":"",r.order[i]+1);
        puts("]}");
    }
    fflush(stdout);
}
static void run(k8_batch *b,int p) {
    uint32_t done=0,ontime=0,points=0,processed=0,missing=0;
    unsigned last=K8_COLD;
    uint64_t start=clock_ms();
    for (unsigned step=0;step<b->count;step++) {
        k8_result_queue r;
        if (k8_schedule(b,done,last,clock_ms()-start,p,&r)) fail("cannot replan");
        unsigned i=r.order[0];
        const k8_job *j=&b->job[i];
        char *tokens=encode(cJSON_CreateIntArray(j->tokens,(int)j->length));
        check_size(snprintf(body,sizeof body,
            "{\"prompt\":%s,\"id_slot\":0,\"cache_prompt\":true,\"temperature\":0,"
            "\"seed\":42,\"stream\":false,\"n_predict\":%u}",tokens,j->output));
        cJSON_free(tokens);
        cJSON *result=call("completion",1);
        uint64_t elapsed=clock_ms()-start;
        if (!cJSON_IsFalse(field(result,"truncated"))) fail("truncated or unverifiable response");
        const char *answer=string(field(result,"content"));
        const char *stop=string(field(result,"stop_type"));
        if (!answer || !stop) fail("missing content or stop_type");
        uint32_t generated=number(field(result,"tokens_predicted"),0,j->output);
        int complete=(*answer && generated && (!strcmp(stop,"eos") || !strcmp(stop,"word")));
        int hit=complete && j->due_ms && elapsed<=j->due_ms;
        if (hit) { ontime++; points+=j->weight; }
        cJSON *n=field(field(result,"timings"),"prompt_n");
        int fresh=-1;
        if (n) {
            fresh=(int)number(n,0,MAXTOK);
            processed+=(unsigned)fresh;
        } else missing++;
        /* Only lower confidence after an observed miss. No cross-batch state. */
        if (last!=K8_COLD && b->reuse_pct) {
            const k8_job *prev=&b->job[last];
            uint32_t common=0;
            while (common<prev->length && common+1<j->length &&
                   prev->tokens[common]==j->tokens[common]) common++;
            if (common>=32 && (fresh<0 || (unsigned)fresh>=j->length))
                b->reuse_pct=0;
        }
        char *a=encode(cJSON_CreateString(answer));
        char *reason=encode(cJSON_CreateString(stop));
        printf("{\"event\":\"answer\",\"job\":%u,\"elapsed_ms\":%" PRIu64
               ",\"prompt_tokens\":%u,\"prompt_n\":%d,\"generated\":%u,\"stop\":%s,"
               "\"complete\":%s,\"on_time\":%s,\"next_reuse_pct\":%u,\"content\":%s}\n",
               i+1,elapsed,j->length,fresh,generated,reason,complete?"true":"false",
               hit?"true":"false",b->reuse_pct,a);
        cJSON_free(a); cJSON_free(reason); cJSON_Delete(result);
        fflush(stdout);
        done|=1u<<i;
        last=i;
    }
    printf("{\"event\":\"measured\",\"policy\":\"%s\",\"on_time\":%u,\"points\":%u,"
           "\"finish_ms\":%" PRIu64 ",\"prompt_n_sum\":%d}\n",
           policies[p],ontime,points,clock_ms()-start,missing?-1:(int)processed);
}
int main(int argc,char **argv) {
    int policy=-1;
    if (argc!=4) fail("k8local check|fifo|prefix|optimal|robust|edf_prefix PORT batch.json");
    for (int i=0;i<=K8_EDF_PREFIX;i++) if (!strcmp(argv[1],policies[i])) policy=i;
    if (policy<0 && strcmp(argv[1],"check")) fail("unknown policy");
    char *end=NULL;
    port=strtol(argv[2],&end,10);
    if (*end || port<1 || port>65535) fail("port out of range");
    cJSON *cfg=load(argv[3]);
    k8_batch b={0};
    validate_batch(&b,cfg);
    if (curl_global_init(CURL_GLOBAL_DEFAULT)!=CURLE_OK) fail("curl init");
    http=curl_easy_init();
    headers=curl_slist_append(NULL,"Content-Type: application/json");
    if (!http || !headers) fail("curl init");
    SET(CURLOPT_HTTPHEADER,headers);
    SET(CURLOPT_PROXY,"");
    SET(CURLOPT_FOLLOWLOCATION,0L);
    SET(CURLOPT_CONNECTTIMEOUT,5L);
    SET(CURLOPT_TIMEOUT,300L);
    SET(CURLOPT_WRITEFUNCTION,sink);
    uint64_t start=clock_ms();
    prepare(&b,cfg);
    cJSON_Delete(cfg);
    printf("{\"event\":\"prepared\",\"ms\":%" PRIu64 "}\n",clock_ms()-start);
    compare(&b);
    if (policy>=0) run(&b,policy);
    curl_slist_free_all(headers);
    curl_easy_cleanup(http);
    curl_global_cleanup();
    return 0;
}
