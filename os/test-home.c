/* Replace only the generator in the agent loop. QEMU separately exercises real weights. */
#define HOME_TEST
#include "home.c"
#include <assert.h>

static int turn, resets;
static const char *replies[]={"GET owner","NOTE answer 391","TASK unsafe x","/bin/sh"};
int k8n_tokenize(k8n_engine *e,const char *s,int chat,int32_t *ids,uint32_t cap,uint32_t *n) {
    (void)e;(void)chat;(void)ids;(void)cap;
    if (turn==1) assert(strstr(s,"Tool data: P owner Test"));
    assert(strstr(s,"P owner Test"));
    *n=1;
    return 0;
}
int k8n_generate(k8n_engine *e,const int32_t *ids,uint32_t n,uint32_t limit,
                 k8n_emit emit_fn,k8n_poll poll,void *user,k8n_stats *stats) {
    (void)e;(void)ids;(void)n;(void)limit;(void)poll;
    const char *s=replies[turn++];
    stats->eos=1;
    return emit_fn(user,0,s,(uint32_t)strlen(s));
}
void k8n_reset(k8n_engine *e) {(void)e;++resets;}
static void run(const char *text) {
    char buf[LINE];
    strcpy(buf,text);
    assert(command(buf));
}
int main(void) {
    char dir[]="/tmp/k8test-XXXXXX";
    assert(mkdtemp(dir) && !chdir(dir));
    engine=(k8n_engine *)(void *)&turn;
    run("pin owner Test");
    run("agent 17 * 23");
    assert(!turn);
    run("agent read owner");
    assert(turn==2 && data.count==1 && *pending);
    strcpy(previous,"User: stale");
    strcpy(last,"stale");
    int accepted_before=resets;
    run("accept");
    assert(data.count==2 && !strcmp(data.entries[1].text,"391"));
    assert(!*previous && !*last && resets==accepted_before+1);
    run("agent propose");
    run("reject");
    run("accept");
    assert(data.count==2);
    run("agent shell");
    assert(!*pending && data.count==2);
    run("task call Call supplier");
    run("snapshot");
    run("done call");
    assert(data.entries[2].kind=='D');
    run("restore");
    assert(data.entries[2].kind=='T');
    book copy={0};
    assert(load_book("state",&copy,0) && copy.count==3);
    assert(!edit("note","owner overwrite") && !edit("task","../x no"));
    strcpy(previous,"User: stale");
    strcpy(last,"stale");
    int before=resets;
    run("update owner Corrected");
    assert(data.count==3 && !strcmp(data.entries[0].text,"Corrected"));
    assert(data.entries[0].kind=='P' && !*previous && !*last && resets==before+1);
    assert(!tool("UPDATE owner unauthorized",last) && !*pending);
    assert(!tool("BROWSE all 0",last) && !*pending);
    assert(!strcmp(data.entries[0].text,"Corrected"));
    const char *mutations[]={"note n New note","pin p New pin","task t New task",
                              "done t","open t","delete t","restore"};
    for (unsigned j=0;j<sizeof mutations/sizeof *mutations;++j) {
        strcpy(previous,"User: stale");
        strcpy(last,"stale");
        before=resets;
        run(mutations[j]);
        assert(!*previous && !*last && resets==before+1);
    }
    strcpy(previous,"User: current");
    strcpy(last,"current");
    before=resets;
    run("get owner");
    run("snapshot");
    run("done missing");
    assert(!strcmp(previous,"User: current") && !strcmp(last,"current") && resets==before);
    char out[OUT];
    char expr[LINE];
    assert(expression("What is 29 * 37?",expr) && !strcmp(expr,"29 * 37"));
    assert(expression("Was ist -12 + 7?",expr) && !strcmp(expr,"-12 + 7"));
    assert(!expression("1+2 and 3+4",expr));
    assert(!expression("5.20+2",expr));
    assert(tool("= 29 * 37",out) && !strcmp(out,"1073"));
    assert(!tool("CAUC 29 * 37",out) && !*pending);
    assert(!calc("9223372036854775807 + 1",out));
    assert(!calc("-9223372036854775808 / -1",out));
    assert(!calc("1 / 0",out) && !calc("1+2x",out));
    assert(!printable("\033[31m") && !printable("\300\200") && printable("Grüße"));
    assert(!unlink("snapshot") && !unlink("state") && !chdir("/") && !rmdir(dir));
    puts("Agent read, propose, accept, reject, isolation and restore OK");
}
