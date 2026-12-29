/* Replace only the generator in the agent loop. QEMU separately exercises real weights. */
#define HOME_TEST
#include "home.c"
#include <assert.h>

static int turn, resets, source_test, fit_test;
static const char *replies[]={"GET owner","NOTE answer 391","TASK unsafe x","/bin/sh"};
int k8n_tokenize(k8n_engine *e,const char *s,int chat,int32_t *ids,uint32_t cap,uint32_t *n) {
    (void)e;(void)chat;(void)ids;(void)cap;
    if (fit_test) { *n=120;return 0; }
    if (source_test) {
        assert(strstr(s,"Source [doc1]: Bonn\nSource [doc2]: Ada Bonn UNKNOWN\nQuestion: Where?"));
        assert(!strstr(s,"private source"));
        *n=source_test==4?128:16;return 0;
    }
    if (turn==1) assert(strstr(s,"Tool data: P owner Test"));
    assert(strstr(s,"P owner Test"));
    *n=1;
    return 0;
}
int k8n_generate(k8n_engine *e,const int32_t *ids,uint32_t n,uint32_t limit,
                 k8n_emit emit_fn,k8n_poll poll,void *user,k8n_stats *stats) {
    (void)e;(void)ids;(void)n;(void)limit;(void)poll;
    if (fit_test) {
        assert(limit==8);stats->generated=8;
        const char *partial="NOTE unsafe partial";
        return emit_fn(user,0,partial,(uint32_t)strlen(partial));
    }
    const char *s=source_test==1?"Bonn":source_test==2?"private source":source_test==3?"UNKNOWN":replies[turn++];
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
    assert(!tool("DOCUMENTS 0",last) && !*pending);
    assert(!tool("RENAME owner renamed",last) && !*pending);
    assert(!tool("RENAME-SOURCE old new",last) && !*pending);
    assert(!tool("PROMOTE owner",last) && !*pending);
    assert(!tool("DONE-MANY call,other",last) && !*pending);
    assert(!tool("OPEN-MANY call,other",last) && !*pending);
    assert(!tool("UNPIN owner",last) && !*pending);
    assert(!tool("RECALL-SOURCE secret site",last) && !tool("RESEARCH-SOURCE secret site | Where?",last));
    assert(!tool("RECALL site",last) && !tool("RESEARCH location | Where?",last));
    assert(!strcmp(data.entries[0].text,"Corrected"));
    const char *mutations[]={"note n New note","pin p New pin","task t New task",
                              "done t","open t","done-many t,call","open-many t,call","rename t work","promote n","unpin n","delete work","restore"};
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
    run("documents 0");
    run("snapshot");
    run("done missing");
    run("done-many call,missing");
    run("rename owner owner");
    run("promote owner");
    assert(!strcmp(previous,"User: current") && !strcmp(last,"current") && resets==before);
    assert(insert(&data,'R',"old_1","Source"));
    assert(insert(&data,'R',"old_3","Source three"));
    assert(insert(&data,'N',"collision_3","Keep"));
    run("rename-source old collision");
    assert(!strcmp(previous,"User: current") && !strcmp(last,"current") && resets==before);
    run("rename-source old new");
    assert(!*previous && !*last && resets==before+1);
    assert(lookup(&data,"old_1")<0 && lookup(&data,"new_1")>=0 && lookup(&data,"new_3")>=0);
    strcpy(previous,"User: current");
    strcpy(last,"current");
    before=resets;
    run("remove-source old");
    assert(!strcmp(previous,"User: current") && !strcmp(last,"current") && resets==before);
    run("remove-source new");
    assert(!*previous && !*last && resets==before+1);
    assert(lookup(&data,"new_1")<0 && lookup(&data,"new_3")<0 && lookup(&data,"collision_3")>=0);
    char out[OUT];
    char expr[LINE];
    assert(expression("What is 29 * 37?",expr) && !strcmp(expr,"29 * 37"));
    assert(expression("Was ist -12 + 7?",expr) && !strcmp(expr,"-12 + 7"));
    assert(!expression("1+2 and 3+4",expr));
    assert(!expression("5.20+2",expr));
    assert(!expression("What is .5 * 2?",expr));
    assert(!expression("Was ist ,5 * 2?",expr));
    assert(!expression("C17+1",expr));
    assert(!expression("29 * 37kg",expr));
    assert(expression("(-29 * 37)?",expr) && !strcmp(expr,"-29 * 37"));
    assert(tool("= 29 * 37",out) && !strcmp(out,"1073"));
    assert(!tool("CAUC 29 * 37",out) && !*pending);
    assert(!calc("9223372036854775807 + 1",out));
    assert(!calc("-9223372036854775808 / -1",out));
    assert(!calc("1 / 0",out) && !calc("1+2x",out));
    assert(!quoted("Site PC17 is Bonn.","17") && !quoted("Bonn","on"));
    assert(quoted("PC17 is Bonn.","Bonn") && quoted("Bonner: Bonn","Bonn"));
    assert(quoted("PC17 is Bonn.","PC17 is Bonn") && !quoted("Ärger","rger"));
    assert(!quoted("Bonn","") && !quoted("Bonn","bonn"));
    assert(!printable("\033[31m") && !printable("\300\200") && printable("Grüße"));
    assert(insert(&data,'R',"doc1","Bonn") && insert(&data,'R',"doc2","Ada Bonn UNKNOWN"));
    assert(insert(&data,'R',"doc3","private source"));
    mem.context=128;
    strcpy(previous,"User: current");
    fit_test=1;
    run("agent-fit try");
    assert(!*pending && !strcmp(previous,"User: current"));
    fit_test=0;
    FILE *capture=tmpfile();
    assert(capture && !fflush(stdout));
    int stdout_fd=dup(STDOUT_FILENO);
    assert(stdout_fd>=0 && dup2(fileno(capture),STDOUT_FILENO)>=0);
    source_test=1;
    run("research bonn BONN | Where?");
    assert(!*pending && !strcmp(last,"Bonn"));
    source_test=2;
    run("based doc1,doc2 Where?");
    assert(!*pending && !strcmp(last,"private source"));
    source_test=3;
    run("based doc1,doc2 Where?");
    assert(!*pending && !strcmp(last,"UNKNOWN"));
    source_test=4;
    run("based doc1,doc2 Where?");
    assert(!fflush(stdout) && dup2(stdout_fd,STDOUT_FILENO)>=0 && !close(stdout_fd));
    rewind(capture);
    char captured[OUT]={0}, *part;
    size_t read=fread(captured,1,sizeof captured-1,capture);
    assert(read && feof(capture) && !fclose(capture));
    assert(strstr(captured,"EXTRACT [doc1] Bonn\nEXTRACT [doc2] Bonn\n"));
    part=strstr(captured,"EXTRACT [doc2] Bonn\n");
    assert(part && !strstr(part+strlen("EXTRACT [doc2] Bonn\n"),"EXTRACT"));
    part=strstr(part,"\nUNKNOWN\n");
    assert(part && strstr(part+strlen("\nUNKNOWN\n"),"\nUNKNOWN\n"));
    assert(!strstr(captured,"private source") && strstr(captured,"ERR inference 3\n"));
    assert(!unlink("snapshot") && !unlink("state") && !chdir("/") && !rmdir(dir));
    puts("Agent read, propose, accept, reject, isolation and restore OK");
}
