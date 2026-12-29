/* One private workspace. Model output never enters the console command parser. */
#define _POSIX_C_SOURCE 200809L
#include "k8_engine.h"
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

enum { CAP=128, KEY=32, VALUE=512, LINE=2048, OUT=8192, CTX=2048 };
typedef struct { char kind,key[KEY+1],text[VALUE+1]; } item;
typedef struct { unsigned count; item entries[CAP]; } book;
static book data;
static char pending[LINE],last[OUT],previous[LINE];
static k8n_engine *engine;
static k8n_memory mem={.size=sizeof mem};

/* Only printable UTF-8. Reject control sequences, overlong encodings and
   direction overrides. The console renders untrusted output as one line. */
static int printable(const char *text) {
    const unsigned char *p=(const unsigned char *)text;
    while (*p) {
        unsigned c=*p++;
        if (c<128) { if (c<32 || c==127) return 0; continue; }
        if (c<194 || c>244) return 0;
        unsigned n=c<224 ? 1 : c<240 ? 2 : 3;
        c&=63u>>n;
        for (unsigned j=0;j<n;++j) {
            if ((*p&192)!=128) return 0;
            c=c*64+(*p++&63);
        }
        if (c<160 || (n==2 && c<2048) || (n==3 && c<65536) ||
            (c>=0xd800 && c<=0xdfff) || c>0x10ffff ||
            (c>=0x2028 && c<=0x202e) || (c>=0x2066 && c<=0x2069)) return 0;
    }
    return 1;
}
static int key_ok(const char *k) {
    return *k && strlen(k)<=KEY &&
        !k[strspn(k,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")];
}
static int lookup(const book *b,const char *k) {
    for (unsigned i=0;i<b->count;++i)
        if (!strcmp(k,b->entries[i].key)) return (int)i;
    return -1;
}
static int insert(book *b,char kind,const char *key,const char *value) {
    if (!key_ok(key) || !*value || strlen(value)>VALUE || !printable(value) ||
        b->count==CAP || lookup(b,key)>=0) return 0;
    item *r=&b->entries[b->count++];
    r->kind=kind;
    strcpy(r->key,key);
    strcpy(r->text,value);
    return 1;
}
/* Only document ingestion accepts an unterminated final line. Track the
   actual byte budget as well as the initial file size. */
static int line(FILE *in,char *s,size_t size,size_t *remaining) {
    size_t i=0;
    int c,bad=0;
    while ((c=getc(in))!=EOF) {
        if (remaining && !*remaining) return -1;
        if (remaining) --*remaining;
        if (c=='\n') break;
        if (!c || i+1>=size) bad=1;
        else s[i++]=(char)c;
    }
    if (ferror(in) || bad || (c==EOF && i && !remaining)) return -1;
    if (c==EOF && !i) return 0;
    if (c=='\n' && i && s[i-1]=='\r') --i;
    s[i]=0;
    return printable(s) ? 1 : -1;
}
static int load_book(const char *name,book *b,int empty_ok) {
    int fd=open(name,O_RDONLY|O_NOFOLLOW|O_NONBLOCK);
    if (fd<0) return errno==ENOENT && empty_ok;
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size>CAP*LINE) {
        close(fd); return 0;
    }
    FILE *f=fdopen(fd,"r");
    if (!f) {close(fd);return 0;}
    char s[LINE];
    int ok=line(f,s,sizeof s,NULL)==1 && !strcmp(s,"K8HOME1");
    while (ok) {
        if (line(f,s,sizeof s,NULL)!=1) {ok=0;break;}
        if (!strcmp(s,"END")) {ok=line(f,s,sizeof s,NULL)==0;break;}
        char *sep;
        if (!s[0] || !strchr("NTDPR",s[0]) || s[1]!=' ' || !(sep=strchr(s+2,' '))) {
            ok=0;break;
        }
        *sep++=0;
        ok=insert(b,s[0],s+2,sep);
    }
    fclose(f);
    return ok;
}
static int write_book(int fd,const book *b) {
    FILE *f=fdopen(fd,"w");
    if (!f) {close(fd);return 0;}
    int ok=fputs("K8HOME1\n",f)>=0;
    for (unsigned i=0;i<b->count && ok;++i) {
        const item *r=&b->entries[i];
        ok=fprintf(f,"%c %s %s\n",r->kind,r->key,r->text)>0;
    }
    ok=ok && fputs("END\n",f)>=0 && !fflush(f) && !fsync(fd);
    return !fclose(f) && ok;
}
/* Once rename has succeeded it is unsafe to continue editing a stale in-memory
   book if the filesystem cannot confirm the directory entry. Re-open first. */
static void sync_directory(int fd) {
    if (fd<0 || fsync(fd) || close(fd)) {
        fputs("Directory sync failed; durability uncertain, reopen workspace\n",stderr);
        exit(2);
    }
}
static int save(const char *name,const book *b) {
    char tmp[]=".new-XXXXXX";
    int fd=mkstemp(tmp);
    if (fd<0) return 0;
    if (!write_book(fd,b) || rename(tmp,name)) {unlink(tmp);return 0;}
    sync_directory(open(".",O_RDONLY|O_DIRECTORY));
    return 1;
}
/* A document group is exactly PREFIX_<canonical source line number>.
   Do not match notebooks, nested prefixes or unrelated lookalike keys. */
static int document_row(const item *r,const char *prefix) {
    size_t n=strlen(prefix);
    if (r->kind!='R' || strncmp(r->key,prefix,n) || r->key[n]!='_') return 0;
    const char *row=r->key+n+1;
    if (*row<'1' || *row>'9' || row[strspn(row,"0123456789")]) return 0;
    return strlen(row)<5 || (strlen(row)==5 && strcmp(row,"65536")<=0);
}
#ifndef HOME_TEST
/* Publish a fresh backup only. Never truncate an existing operator file.
   Keep the same directory descriptor through creation, cleanup and sync. */
static int export_book(const char *path,const book *b,int tasks) {
    if (*path!='/' || !b->count) return 2;
    unsigned selected=0;
    size_t bytes=0;
    if (tasks) {
        for (unsigned i=0;i<b->count;++i) {
            const item *r=&b->entries[i];
            if (r->kind!='T') continue;
            bytes+=strlen(r->key)+strlen(r->text)+2;
            ++selected;
        }
        /* The result must fit the corresponding bounded task-list import. */
        if (!selected || bytes>65536) return 2;
    }
    const char *leaf=strrchr(path,'/')+1;
    char *parent=strndup(path,(size_t)(leaf-path));
    if (!parent) return 2;
    int dir=open(parent,O_RDONLY|O_DIRECTORY);
    free(parent);
    if (dir<0) return 2;
    int fd=openat(dir,leaf,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600);
    if (fd<0) {close(dir);return 2;}
    int ok;
    if (tasks) {
        FILE *f=fdopen(fd,"w");
        if (!f) {close(fd);ok=0;}
        else {
            ok=1;
            for (unsigned i=0;i<b->count && ok;++i) {
                const item *r=&b->entries[i];
                if (r->kind=='T') ok=fprintf(f,"%s %s\n",r->key,r->text)>0;
            }
            ok=ok && !fflush(f) && !fsync(fd);
            ok=!fclose(f) && ok;
        }
    } else ok=write_book(fd,b);
    if (!ok) unlinkat(dir,leaf,0);
    sync_directory(dir);
    return ok ? 0 : 2;
}

/* Only an operator may ingest a file. Parse all records before publishing. */
static int ingest(const char *path,const char *prefix,int replace,int plan) {
    if (*path!='/' || !key_ok(prefix) || strlen(prefix)>24) return 2;
    int fd=open(path,O_NOFOLLOW|O_NONBLOCK|O_RDONLY);
    if (fd<0) return 2;
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size>65536) {
        close(fd); return 2;
    }
    FILE *f=fdopen(fd,"r");
    if (!f) {close(fd);return 2;}
    book next={0};
    unsigned removed=0;
    for (unsigned i=0;i<data.count;++i) {
        if (document_row(&data.entries[i],prefix)) ++removed;
        else next.entries[next.count++]=data.entries[i];
    }
    if ((!replace && removed) || (replace && !removed)) {
        fclose(f);
        if (plan) fputs(replace?"ERR source prefix missing\n":"ERR source prefix exists\n",stderr);
        return 2;
    }
    unsigned retained=next.count;
    /* Allow a UTF-8 BOM only at the beginning of a document, in
       addition to the maximum line length and optional CR. */
    char key[KEY+1],buf[VALUE+5];
    unsigned row=0;
    int rc;
    size_t remaining=65536;
    while ((rc=line(f,buf,sizeof buf,&remaining))==1) {
        if (++row>65536) {rc=-1;break;}
        const char *value=buf;
        if (row==1 && !strncmp(buf,"\xef\xbb\xbf",3)) value+=3;
        if (!*value) continue;
        snprintf(key,sizeof key,"%s_%u",prefix,row);
        if (!insert(&next,'R',key,value)) {
            if (plan) {
                if (lookup(&next,key)>=0) fprintf(stderr,"ERR key collision [%s]\n",key);
                else if (strlen(value)>VALUE || !printable(value)) fputs("ERR invalid source line\n",stderr);
                else fputs("ERR workspace capacity\n",stderr);
            }
            rc=-1;break;
        }
    }
    fclose(f);
    if (rc || next.count==retained) return 2;
    if (plan) {
        printf("INGEST PLAN mode=%s remove=%u add=%u used=%u limit=%u free=%u\n",
               replace?"replace":"new",removed,next.count-retained,next.count,
               (unsigned)CAP,(unsigned)CAP-next.count);
        return 0;
    }
    if (!save("state",&next)) return 2;
    if (replace) printf("Replaced %u source lines with %u\n",removed,next.count-retained);
    else printf("Imported %u source lines\n",next.count-retained);
    return 0;
}

/* Operator-only task lists use explicit keys, not model-generated commands.
   Validate the whole file before one atomic state publication. */
static int ingest_tasks(const char *path,int plan) {
    if (*path!='/') return 2;
    int fd=open(path,O_NOFOLLOW|O_NONBLOCK|O_RDONLY);
    if (fd<0) return 2;
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size>65536) {
        close(fd);return 2;
    }
    FILE *f=fdopen(fd,"r");
    if (!f) {close(fd);return 2;}
    book next=data;
    char buf[KEY+VALUE+6];
    size_t remaining=65536;
    unsigned row=0;
    int rc;
    while ((rc=line(f,buf,sizeof buf,&remaining))==1) {
        char *value=buf;
        if (++row==1 && !strncmp(buf,"\xef\xbb\xbf",3)) value+=3;
        if (!*value) continue;
        char *sep=strchr(value,' ');
        if (!sep) {rc=-1;break;}
        *sep++=0;
        if (!insert(&next,'T',value,sep)) {rc=-1;break;}
    }
    fclose(f);
    if (rc || next.count==data.count) {
        fputs("Invalid, conflicting or oversized task list\n",stderr);
        return 2;
    }
    if (plan) {
        printf("TASK PLAN add=%u used=%u limit=%u free=%u\n",
               next.count-data.count,next.count,(unsigned)CAP,(unsigned)CAP-next.count);
        return 0;
    }
    if (!save("state",&next)) return 2;
    printf("Imported %u open tasks\n",next.count-data.count);
    return 0;
}

#endif
/* Committed workspace mutations invalidate earlier answers and their KV
   prefix, including model proposals accepted by the operator. */
static void clear_context(void) {
    previous[0]=last[0]=0;
    if (engine) k8n_reset(engine);
}
static int edit(const char *op,const char *args) {
    book next=data;
    int i=lookup(&next,args);
    if (!strcmp(op,"restore") && !*args) {
        next.count=0;
        if (!load_book("snapshot",&next,0)) return 0;
    } else if (!strcmp(op,"done") || !strcmp(op,"open")) {
        if (i<0 || !strchr("TD",next.entries[i].kind)) return 0;
        next.entries[i].kind=op[0]=='d'?'D':'T';
    } else if (!strcmp(op,"done-many") || !strcmp(op,"open-many")) {
        /* Validate every explicit key before publishing a single transaction. */
        const char *part=args;
        unsigned selected=0;
        unsigned char seen[CAP]={0};
        for (;;) {
            size_t len=strcspn(part,",");
            if (!len || len>KEY || selected==8) return 0;
            char key[KEY+1]={0};
            memcpy(key,part,len);
            int target=key_ok(key)?lookup(&next,key):-1;
            if (target<0 || seen[target] || !strchr("TD",next.entries[target].kind)) return 0;
            seen[target]=1;
            ++selected;
            next.entries[target].kind=op[0]=='d'?'D':'T';
            if (!part[len]) break;
            part+=len+1;
        }
    } else if (!strcmp(op,"remove-source")) {
        if (!key_ok(args) || strlen(args)>24) return 0;
        unsigned retained=0;
        for (unsigned j=0;j<data.count;++j)
            if (!document_row(&data.entries[j],args))
                next.entries[retained++]=data.entries[j];
        if (retained==data.count) return 0;
        next.count=retained;
    } else if (!strcmp(op,"rename-source")) {
        const char *split=strchr(args,' ');
        if (!split || split-args>24) return 0;
        char old[25]={0};
        memcpy(old,args,(size_t)(split-args));
        const char *replacement=split+1;
        size_t length=strlen(replacement);
        if (!key_ok(old) || length>24 || !key_ok(replacement) ||
            !strcmp(old,replacement)) return 0;
        unsigned renamed=0;
        for (unsigned j=0;j<data.count;++j) {
            const item *r=&data.entries[j];
            if (document_row(r,replacement)) return 0;
            if (!document_row(r,old)) continue;
            const char *suffix=r->key+strlen(old);
            char key[KEY+1];
            /* Canonical suffix is '_' followed by at most five digits. */
            if (length+strlen(suffix)>KEY) return 0;
            memcpy(key,replacement,length);
            strcpy(key+length,suffix);
            if (lookup(&data,key)>=0) return 0;
            strcpy(next.entries[j].key,key);
            ++renamed;
        }
        if (!renamed) return 0;
    } else if (!strcmp(op,"promote") || !strcmp(op,"unpin")) {
        char from=op[0]=='p'?'N':'P';
        if (i<0 || next.entries[i].kind!=from) return 0;
        next.entries[i].kind=from=='N'?'P':'N';
    } else if (!strcmp(op,"delete")) {
        if (i<0) return 0;
        next.entries[i]=next.entries[--next.count];
    } else {
        const char *split=strchr(args,' ');
        if (!split || split-args>KEY) return 0;
        char k[KEY+1]={0};
        memcpy(k,args,(size_t)(split-args));
        if (!strcmp(op,"rename")) {
            int target=lookup(&next,k);
            const char *replacement=split+1;
            if (target<0 || next.entries[target].kind=='R' || !key_ok(replacement) ||
                lookup(&next,replacement)>=0) return 0;
            strcpy(next.entries[target].key,replacement);
        } else if (!strcmp(op,"update")) {
            int target=lookup(&next,k);
            const char *value=split+1;
            if (target<0 || next.entries[target].kind=='R' || !*value ||
                strlen(value)>VALUE || !printable(value)) return 0;
            strcpy(next.entries[target].text,value);
        } else {
            char kind=!strcmp(op,"note")?'N':!strcmp(op,"task")?'T':!strcmp(op,"pin")?'P':0;
            if (!kind || !insert(&next,kind,k,split+1)) return 0;
        }
    }
    if (!save("state",&next)) return 0;
    data=next;
    clear_context();
    return 1;
}
static int number(const char *s,long long *v,const char **end) {
    char *tail;
    errno=0;
    *v=strtoll(s,&tail,10);
    *end=tail;
    return !errno && tail!=s;
}
static int calc(const char *s,char *out) {
    long long x,y,z;
    const char *p;
    if (!number(s,&x,&p) || !*p) return 0;
    while (*p==' ') ++p;
    char op=*p;
    if (!op || !number(p+1,&y,&p) || *p) return 0;
    switch (op) {
    case '+': if (__builtin_add_overflow(x,y,&z)) return 0; break;
    case '-': if (__builtin_sub_overflow(x,y,&z)) return 0; break;
    case '*': if (__builtin_mul_overflow(x,y,&z)) return 0; break;
    case '/': case '%':
        if (!y || (x==LLONG_MIN && y==-1)) return 0;
        z=op=='/' ? x/y : x%y;
        break;
    default: return 0;
    }
    snprintf(out,OUT,"%lld",z);
    return 1;
}
static void query(const char *op,const char *arg,char *out) {
    size_t used=0;
    for (unsigned i=0;i<data.count;++i) {
        const item *r=&data.entries[i];
        if (!strcmp(op,"get") && strcmp(r->key,arg)) continue;
        if (!strcmp(op,"tasks") && !strchr("TD",r->kind)) continue;
        if (!strcmp(op,"find") && !strstr(r->key,arg) && !strstr(r->text,arg)) continue;
        if (!strcmp(op,"pins") && r->kind!='P') continue;
        if (used+KEY+VALUE+12>=OUT) {strcpy(out+used," [...]");return;}
        used+=(size_t)sprintf(out+used,"%s%c %s %s",used?" | ":"",r->kind,r->key,r->text);
    }
    if (!used) strcpy(out,"(empty)");
}
/* Shared record capacity: every source line consumes one slot, not one
   document. Never print record contents, invoke inference or edit storage. */
static void capacity(const char *label) {
    unsigned notes=0,pins=0,open=0,done=0,sources=0;
    for (unsigned i=0;i<data.count;++i) {
        switch (data.entries[i].kind) {
        case 'N': ++notes; break;
        case 'P': ++pins; break;
        case 'T': ++open; break;
        case 'D': ++done; break;
        case 'R': ++sources; break;
        }
    }
    printf("%s used=%u limit=%u free=%u notes=%u pins=%u open=%u done=%u source_lines=%u\n",
           label,data.count,(unsigned)CAP,(unsigned)CAP-data.count,notes,pins,open,done,sources);
}
/* Operator-only task totals, using the same literal filter as browse. */
static void progress(const char *term) {
    unsigned open=0,done=0;
    for (unsigned i=0;i<data.count;++i) {
        const item *r=&data.entries[i];
        if (*term && !strstr(r->key,term) && !strstr(r->text,term)) continue;
        if (r->kind=='T') ++open;
        else if (r->kind=='D') ++done;
    }
    printf("PROGRESS total=%u open=%u done=%u percent=",open+done,open,done);
    if (open+done) printf("%u",100U*done/(open+done));
    else printf("n/a");
    putchar('\n');
}
/* Operator-only bounded paging, separate from the model's tool vocabulary.
   Count all matches, then show at most eight complete records. */
static void browse(char *args) {
    char *offset=strchr(args,' ');
    if (!offset) goto invalid;
    *offset++=0;
    char *term=strchr(offset,' ');
    if (term) *term++=0;
    else term=offset+strlen(offset);
    const char *kinds=NULL;
    if (!strcmp(args,"all")) kinds="NTDPR";
    else if (!strcmp(args,"notes")) kinds="N";
    else if (!strcmp(args,"pins")) kinds="P";
    else if (!strcmp(args,"tasks")) kinds="TD";
    else if (!strcmp(args,"todo")) kinds="T";
    else if (!strcmp(args,"done")) kinds="D";
    else if (!strcmp(args,"sources")) kinds="R";
    if (!kinds || !*offset || offset[strspn(offset,"0123456789")]) goto invalid;
    const char *end;
    long long skip;
    if (!number(offset,&skip,&end) || *end || skip<0 || skip>CAP) goto invalid;
    unsigned matches=0, shown=0;
    for (unsigned i=0;i<data.count;++i) {
        const item *r=&data.entries[i];
        if (!strchr(kinds,r->kind) || (*term && !strstr(r->key,term) && !strstr(r->text,term))) continue;
        if (matches++<(unsigned)skip || shown==8) continue;
        printf("%c %s %s\n",r->kind,r->key,r->text);
        ++shown;
    }
    printf("PAGE offset=%lld shown=%u total=%u",skip,shown,matches);
    if ((unsigned)skip+shown<matches) printf(" next=%u",(unsigned)skip+shown);
    else printf(" next=end");
    putchar('\n');
    return;
invalid:
    puts("ERR browse KIND OFFSET [TEXT]");
}
/* Operator-only source catalog, grouping canonical keys exactly as scoped
   retrieval does. No source text is exposed and no model context is changed. */
typedef struct { char prefix[25]; unsigned count,first,last; } source_group;
static int group_order(const void *a,const void *b) {
    return strcmp(((const source_group *)a)->prefix,((const source_group *)b)->prefix);
}
static void documents(const char *arg) {
    long long skip;
    const char *end;
    if (!*arg || arg[strspn(arg,"0123456789")] || !number(arg,&skip,&end) || *end || skip<0 || skip>CAP) {
        puts("ERR documents OFFSET");return;
    }
    source_group groups[CAP]={0};
    unsigned total=0,ungrouped=0;
    for (unsigned i=0;i<data.count;++i) {
        const item *r=&data.entries[i];
        if (r->kind!='R') continue;
        const char *sep=strrchr(r->key,'_');
        if (!sep || sep==r->key || sep-r->key>24) {++ungrouped;continue;}
        char prefix[25]={0};
        memcpy(prefix,r->key,(size_t)(sep-r->key));
        if (!document_row(r,prefix)) {++ungrouped;continue;}
        unsigned row=(unsigned)strtoul(sep+1,NULL,10);
        unsigned g=0;
        while (g<total && strcmp(groups[g].prefix,prefix)) ++g;
        if (g==total) {
            strcpy(groups[g].prefix,prefix);
            groups[g].first=groups[g].last=row;
            ++total;
        }
        ++groups[g].count;
        if (row<groups[g].first) groups[g].first=row;
        if (row>groups[g].last) groups[g].last=row;
    }
    qsort(groups,total,sizeof groups[0],group_order);
    unsigned shown=0;
    for (unsigned i=(unsigned)skip;i<total && shown<8;++i,++shown)
        printf("DOCUMENT [%s] lines=%u first=%u last=%u\n",groups[i].prefix,groups[i].count,groups[i].first,groups[i].last);
    printf("DOCUMENTS offset=%lld shown=%u total=%u ungrouped=%u",skip,shown,total,ungrouped);
    if ((unsigned)skip+shown<total) printf(" next=%u",(unsigned)skip+shown);
    else printf(" next=end");
    putchar('\n');
}
/* Read one exact source group, in numerical source-line order even after
   importing a backup whose records were stored in another order. */
typedef struct { const item *record; unsigned row; } source_line;
static int source_order(const void *a,const void *b) {
    unsigned x=((const source_line *)a)->row,y=((const source_line *)b)->row;
    return (x>y)-(x<y);
}
static void document(char *args) {
    char *offset=strchr(args,' ');
    long long skip;
    const char *end;
    if (!offset) goto invalid;
    *offset++=0;
    if (!key_ok(args) || strlen(args)>24 || !*offset ||
        offset[strspn(offset,"0123456789")] || !number(offset,&skip,&end) ||
        *end || skip<0 || skip>CAP) goto invalid;
    source_line rows[CAP];
    unsigned total=0,shown=0;
    size_t suffix=strlen(args)+1;
    for (unsigned i=0;i<data.count;++i) {
        const item *r=&data.entries[i];
        if (document_row(r,args))
            rows[total++]=(source_line){r,(unsigned)strtoul(r->key+suffix,NULL,10)};
    }
    qsort(rows,total,sizeof rows[0],source_order);
    for (unsigned i=(unsigned)skip;i<total && shown<8;++i,++shown)
        printf("SOURCE [%s] %s\n",rows[i].record->key,rows[i].record->text);
    printf("DOCUMENT PAGE [%s] offset=%lld shown=%u total=%u",args,skip,shown,total);
    if ((unsigned)skip+shown<total) printf(" next=%u",(unsigned)skip+shown);
    else printf(" next=end");
    putchar('\n');
    return;
invalid:
    puts("ERR document PREFIX OFFSET");
}
/* Read the physical source-line neighborhood of a canonical match.
   A blank/deleted row remains absent rather than borrowing a distant line. */
static void document_around(char *args) {
    char *radius=strchr(args,' ');
    const char *end;
    long long range;
    if (!radius) goto invalid;
    *radius++=0;
    if (!key_ok(args) || !*radius || radius[strspn(radius,"0123456789")] ||
        !number(radius,&range,&end) || *end || range<0 || range>3) goto invalid;
    const char *sep=strrchr(args,'_');
    if (!sep || sep==args || sep-args>24) goto invalid;
    char prefix[25]={0};
    memcpy(prefix,args,(size_t)(sep-args));
    const item *center=NULL;
    for (unsigned i=0;i<data.count;++i)
        if (!strcmp(data.entries[i].key,args)) {center=&data.entries[i];break;}
    if (!center || !document_row(center,prefix)) goto invalid;
    unsigned row=(unsigned)strtoul(sep+1,NULL,10), radius_n=(unsigned)range;
    unsigned low=row>radius_n?row-radius_n:1;
    unsigned high=row+radius_n>65536?65536:row+radius_n;
    source_line rows[7];
    unsigned total=0;
    for (unsigned i=0;i<data.count;++i) {
        const item *r=&data.entries[i];
        if (!document_row(r,prefix)) continue;
        unsigned n=(unsigned)strtoul(r->key+strlen(prefix)+1,NULL,10);
        if (n>=low && n<=high) rows[total++]=(source_line){r,n};
    }
    qsort(rows,total,sizeof rows[0],source_order);
    for (unsigned i=0;i<total;++i)
        printf("SOURCE [%s] %s\n",rows[i].record->key,rows[i].record->text);
    printf("DOCUMENT AROUND [%s] first=%u last=%u shown=%u\n",args,low,high,total);
    return;
invalid:
    puts("ERR document-around KEY RADIUS (0-3; existing canonical source required)");
}
typedef struct { char s[OUT]; size_t len; int single,stop; } answer;
static int emit(void *ctx,int32_t id,const char *p,uint32_t n) {
    (void)id;
    answer *a=ctx;
    if (a->single) {
        while (!a->len && n && (*p=='\r' || *p=='\n')) {++p;--n;}
        for (uint32_t j=0;j<n;++j) {
            if (p[j]=='\r' || p[j]=='\n') {a->stop=1;n=j;break;}
        }
    }
    if (n>=OUT-a->len || memchr(p,0,n)) {a->stop=0;return 1;}
    memcpy(a->s+a->len,p,n);
    a->len+=n;
    return a->stop;
}
static int infer(const char *prompt,unsigned limit,int single,int fit) {
    int32_t ids[CTX];
    uint32_t n=0;
    k8n_stats stats={.size=sizeof stats};
    answer a={.single=single};
    last[0]=0;
    if (!engine) {puts("ERR no model");return 0;}
    int rc=k8n_tokenize(engine,prompt,0,ids,mem.context,&n);
    if (!rc && fit && limit>mem.context-n) limit=mem.context-n;
    if (!rc && !limit) rc=K8N_CONTEXT;
    if (!rc && fit==2) printf("AGENT BUDGET prompt=%u context=%u limit=%u\n",n,mem.context,limit);
    if (!rc) rc=k8n_generate(engine,ids,n,limit,emit,NULL,&a,&stats);
    if (rc==K8N_CANCELLED && a.stop) rc=0;
    if (rc) {printf("ERR inference %d\n",rc);return 0;}
    for (size_t j=0;j<a.len;++j)
        if (strchr("\r\n\t",a.s[j])) a.s[j]=' ';
    if (!printable(a.s)) {puts("ERR invalid model text");return 0;}
    char *s=a.s;
    while (*s==' ') ++s;
    size_t len=strlen(s);
    while (len && s[len-1]==' ') s[--len]=0;
    if (single && !a.stop && !stats.eos && stats.generated==limit) {
        puts("ERR truncated line");return 0;
    }
    strcpy(last,s);
    if (!single) printf("MODEL %s\n",last);
    printf("USAGE prompt=%u reused=%u generated=%u us=%" PRIu64 "\n",
           stats.prompt,stats.reused,stats.generated,stats.total_us);
    return 1;
}
/* Operator-only raw completion controls. A budget inspection tokenizes
   exactly the raw prompt without running inference or touching the KV cache. */
static void budget(const char *prompt) {
    int32_t ids[CTX];
    uint32_t n=0;
    if (!engine) {puts("ERR no model");return;}
    if (!*prompt) {puts("ERR budget TEXT");return;}
    int rc=k8n_tokenize(engine,prompt,0,ids,mem.context,&n);
    if (rc) {printf("ERR inference %d\n",rc);return;}
    printf("BUDGET prompt=%u context=%u remaining=%u completion_max=%u\n",
           n,mem.context,mem.context-n,mem.context-n>256?256:mem.context-n);
}
static const char *completion_args(const char *args,unsigned max,unsigned *out) {
    const char *end;
    long long limit;
    if (*args=='0' || *args<'1' || *args>'9' ||
        !number(args,&limit,&end) || *end!=' ' || !end[1] ||
        limit<1 || limit>max) return NULL;
    *out=(unsigned)limit;
    return end+1;
}
static void complete(const char *args) {
    unsigned limit;
    const char *prompt=completion_args(args,256,&limit);
    if (!prompt) {puts("ERR complete LIMIT TEXT (1-256)");return;}
    infer(prompt,limit,0,0);
}
/* The model has a deliberately smaller vocabulary than the operator.
   Proposals never modify state. Only the next operator command may commit. */
static int tool(const char *text,char *out) {
    if (!strncmp(text,"CALC ",5) || text[0]=='=') {
        if (!calc(text+(text[0]=='='?1:5),out)) strcpy(out,"invalid calculation");
    } else if (!strncmp(text,"GET ",4) && key_ok(text+4)) query("get",text+4,out);
    else if (!strncmp(text,"FIND ",5) && text[5]) query("find",text+5,out);
    else if (!strcmp(text,"TASKS")) query("tasks","",out);
    else if (!strncmp(text,"NOTE ",5) || !strncmp(text,"TASK ",5)) {
        if (strlen(text)>=LINE) return 0;
        strcpy(pending,text);
        printf("PROPOSAL %s (type accept or reject)\n",pending);
        return 0;
    } else return 0;
    return 1;
}
/* For a single expression in a question the model selects the calculator,
   but the original operands are authoritative. Never guess across two spans. */
static int expression(const char *q,char *dest) {
    const char *start=strpbrk(q,"0123456789");
    if (!start) return 0;
    while (start>q && strchr("+-",start[-1])) --start;
    /* Reject fractions like ".5 * 2", identifiers and unsupported prefixes. */
    if (start>q && !strchr(" (:[",start[-1])) return 0;
    const char *end=start+strspn(start,"0123456789 +-*/%");
    if (strpbrk(end,"0123456789") || end-start>=LINE) return 0;
    if (*end && end[-1]!=' ' && !strchr("?!.,:;)]",*end)) return 0;
    while (end>start && end[-1]==' ') --end;
    memcpy(dest,start,(size_t)(end-start));
    dest[end-start]=0;
    return strpbrk(dest+1,"+-*/%")!=NULL;
}
static int question_prompt(const char *question,int tools,char *prompt,size_t cap) {
    char pins[OUT];
    query("pins","",pins);
    if (strlen(pins)>=OUT-KEY-VALUE-12) {
        puts("ERR excessive pinned context");return 0;
    }
    const char *rules=tools ?
        "Return a final answer or one exact command: GET key, FIND word, TASKS, "
        "= integer op integer, NOTE key text, TASK key text.\n"
        "User: What is 6 * 9?\nAssistant: = 6 * 9\n"
        "User: What is 43 + 8?\nAssistant: = 43 + 8\n":"";
    int n=snprintf(prompt,cap,"%sMemory: %s\n%sUser: %s\nAssistant:",rules,pins,previous,question);
    if (n<0 || (size_t)n>=cap) {puts("ERR question context");return 0;}
    return 1;
}
static void ask_budget(const char *question) {
    char prompt[4*OUT];
    int32_t ids[CTX];
    uint32_t n=0;
    if (!engine) {puts("ERR no model");return;}
    if (!*question) {puts("ERR ask-budget QUESTION");return;}
    if (!question_prompt(question,0,prompt,sizeof prompt)) return;
    int rc=k8n_tokenize(engine,prompt,0,ids,mem.context,&n);
    if (rc) {printf("ERR inference %d\n",rc);return;}
    unsigned remaining=mem.context-n;
    printf("ASK BUDGET prompt=%u context=%u remaining=%u answer_max=%u\n",
           n,mem.context,remaining,remaining>96?96:remaining);
}
static void ask(const char *question,int tools,unsigned limit,int fit) {
    char prompt[4*OUT],result[OUT];
    if (tools && (!strncmp(question,"CALC ",5) ||
                  (*question && !question[strspn(question,"0123456789 +-*/%")]))) {
        if (calc(question[0]=='C'?question+5:question,result)) printf("DIRECT CALC %s\n",result);
        else puts("ERR calculation");
        return;
    }
    if (!question_prompt(question,tools,prompt,sizeof prompt)) return;
    if (tools && !fit) previous[0]=0;
    for (unsigned step=0;step<3;++step) {
        if (!infer(prompt,limit,tools,fit)) return;
        previous[0]=0;
        if (!tools) break;
        printf("MODEL %s\n",last);
        char expr[LINE];
        if ((last[0]=='=' || !strncmp(last,"CALC ",5)) && strpbrk(question,"0123456789")) {
            if (!expression(question,expr)) {puts("ERR ambiguous expression");return;}
            printf("INPUT %s\n",expr);
            if (calc(expr,result)) printf("TOOL %s\n",result);
            else puts("ERR calculation");
            return;
        }
        if (!tool(last,result)) break;
        printf("TOOL %s\n",result);
        if (!strncmp(last,"CALC ",5) || last[0]=='=') return;
        if (step==2) {puts("ERR tool limit");return;}
        size_t used=strlen(prompt);
        int n=snprintf(prompt+used,sizeof prompt-used," %s\nTool data: %s\nAssistant:",last,result);
        if (n<0 || (size_t)n>=sizeof prompt-used) {puts("ERR tool context");return;}
    }
    if (!*pending && strlen(question)+strlen(last)+32<LINE) {
        strcpy(previous,"User: ");
        strcat(previous,question);
        strcat(previous,"\nAssistant: ");
        strcat(previous,last);
        strcat(previous,"\n");
    }
}
/* Operator-scoped local retrieval. ASCII folds explicitly, UTF-8 bytes stay
   intact. No locale tables, embedding server, corpus copies or heap index. */
enum { SOURCES=3, TERMS=8, HITS=8 };
typedef struct { const char *s; size_t len; } word;
static int word_byte(unsigned char c) {
    return c>=128 || (c>='0' && c<='9') || (c>='A' && c<='Z') ||
        (c>='a' && c<='z') || c=='_';
}
static int next_word(const char **cursor,word *w) {
    const char *p=*cursor;
    while (*p && !word_byte((unsigned char)*p)) ++p;
    w->s=p;
    while (word_byte((unsigned char)*p)) ++p;
    w->len=(size_t)(p-w->s);
    *cursor=p;
    return w->len!=0;
}
static unsigned fold(unsigned char c) {
    return c>='A' && c<='Z' ? c+32u : c;
}
static int same_word(word a,word b) {
    if (a.len!=b.len) return 0;
    for (size_t i=0;i<a.len;++i)
        if (fold((unsigned char)a.s[i])!=fold((unsigned char)b.s[i])) return 0;
    return 1;
}
/* Do not certify "17" from "PC17", or "on" from "Bonn". */
static int quoted(const char *text,const char *s) {
    size_t n=strlen(s);
    if (!n) return 0;
    for (const char *p=text;(p=strstr(p,s))!=NULL;++p) {
        if (p>text && word_byte((unsigned char)s[0]) && word_byte((unsigned char)p[-1])) continue;
        if (word_byte((unsigned char)s[n-1]) && word_byte((unsigned char)p[n])) continue;
        return 1;
    }
    return 0;
}
/* Smallest contiguous word window containing all query terms. */
static unsigned window_size(const char *s,const word *terms,unsigned count) {
    unsigned seen[TERMS]={0},position=0,best=UINT_MAX;
    word w;
    while (next_word(&s,&w)) {
        ++position;
        for (unsigned j=0;j<count;++j) {
            if (!same_word(terms[j],w)) continue;
            seen[j]=position;
            unsigned first=position;
            for (unsigned k=0;k<count;++k)
                if (seen[k]<first) first=seen[k];
            if (first && position-first+1<best) best=position-first+1;
            break;
        }
    }
    return best;
}
static void source_answer(const item *const *selected,unsigned count,const char *q) {
    char prompt[LINE+SOURCES*(KEY+VALUE+32)+256];
    const char *rules=count==1 ?
        "Answer from this single quoted source only. If absent say UNKNOWN.\n" :
        "Quote one source or UNKNOWN.\n";
    size_t used=strlen(rules);
    memcpy(prompt,rules,used+1);
    for (unsigned j=0;j<count;++j) {
        const item *r=selected[j];
        int n=snprintf(prompt+used,sizeof prompt-used,"Source [%s]: %s\n",r->key,r->text);
        if (n<0 || (size_t)n>=sizeof prompt-used) {puts("ERR source context");return;}
        used+=(size_t)n;
    }
    int written=snprintf(prompt+used,sizeof prompt-used,"Question: %s\nAnswer:",q);
    if (written<0 || (size_t)written>=sizeof prompt-used) {puts("ERR source context");return;}
    for (unsigned j=0;j<count;++j)
        printf("SOURCE [%s] %s\n",selected[j]->key,selected[j]->text);
    if (!infer(prompt,96,1,1)) return;
    size_t n=strlen(last);
    if (n && last[n-1]=='.') last[--n]=0;
    unsigned matches=0;
    /* UNKNOWN is the explicit abstention, even if a source contains that word. */
    if (n && strcmp(last,"UNKNOWN"))
        for (unsigned j=0;j<count;++j)
            if (quoted(selected[j]->text,last)) {
                printf("EXTRACT [%s] %s\n",selected[j]->key,last);
                ++matches;
            }
    if (!matches) puts("UNKNOWN");
}
/* Explicit operator selection only, bounded to three complete source lines.
   Validate the entire selection before disclosing any source or invoking inference. */
static void based(char *args) {
    const item *selected[SOURCES];
    unsigned count=0;
    char *q=strchr(args,' ');
    if (!q || !q[1] || !q[1+strspn(q+1," ")]) {
        puts("ERR based KEY[,KEY,KEY] QUESTION");return;
    }
    *q++=0;
    for (char *key=args; key;) {
        char *next=strchr(key,',');
        if (next) *next++=0;
        if (!key_ok(key) || count==SOURCES) {
            puts("ERR source selection");return;
        }
        int i=lookup(&data,key);
        if (i<0 || data.entries[i].kind!='R') {puts("ERR missing source");return;}
        const item *r=&data.entries[i];
        for (unsigned j=0;j<count;++j)
            if (selected[j]==r) {puts("ERR duplicate source");return;}
        selected[count++]=r;
        key=next;
    }
    source_answer(selected,count,q);
}
static void recall(char *args,int research,int scoped,int paged) {
    char *prefix=NULL;
    if (scoped) {
        char *sep=strchr(args,' ');
        if (!sep) {puts("ERR source scope");return;}
        *sep++=0;
        if (!key_ok(args) || strlen(args)>24) {puts("ERR source scope");return;}
        prefix=args;
        args=sep;
    }
    unsigned skip=0;
    if (paged) {
        char *sep=strchr(args,' ');
        const char *end;
        long long offset;
        if (sep) *sep++=0;
        if (!sep || !*args || args[strspn(args,"0123456789")] ||
            !number(args,&offset,&end) || *end || offset<0 || offset>CAP) {
            puts("ERR recall page OFFSET TERMS");return;
        }
        skip=(unsigned)offset;
        args=sep;
    }
    char *question=NULL;
    if (research) {
        question=strchr(args,'|');
        if (!question) {puts("ERR research TERMS | QUESTION");return;}
        *question++=0;
        question+=strspn(question," ");
        if (!*question) {puts("ERR research TERMS | QUESTION");return;}
    }
    word terms[TERMS],w;
    unsigned count=0;
    const char *s=args;
    while (next_word(&s,&w)) {
        unsigned j=0;
        while (j<count && !same_word(terms[j],w)) ++j;
        if (j<count) continue;
        if (count==TERMS || w.len>VALUE) {puts("ERR search limit");return;}
        terms[count++]=w;
    }
    if (!count) {puts("ERR missing search terms");return;}
    /* All matches cost only CAP bounded pointers and scores. Preserve the
       existing relevance/key order across pages; legacy output stays unchanged. */
    const item *hits[CAP];
    unsigned spans[CAP],total=0;
    for (unsigned i=0;i<data.count;++i) {
        const item *r=&data.entries[i];
        if (r->kind!='R' || (prefix && !document_row(r,prefix))) continue;
        unsigned span=window_size(r->text,terms,count);
        if (span==UINT_MAX) continue;
        unsigned at=0;
        while (at<total && (spans[at]<span ||
               (spans[at]==span && strcmp(hits[at]->key,r->key)<0))) ++at;
        for (unsigned k=total;k>at;--k) {
            hits[k]=hits[k-1];
            spans[k]=spans[k-1];
        }
        hits[at]=r;
        spans[at]=span;
        ++total;
    }
    if (!total && !paged) {puts("UNKNOWN");return;}
    if (research) {
        if (total>SOURCES) {
            printf("ERR %u matching sources; narrow search or use based\n",total);
            return;
        }
        source_answer(hits,total,question);
        return;
    }
    unsigned shown=0;
    for (unsigned j=skip;j<total && shown<HITS;++j,++shown)
        printf("MATCH [%s] %s\n",hits[j]->key,hits[j]->text);
    if (paged) {
        printf("MATCH PAGE offset=%u shown=%u total=%u",skip,shown,total);
        if (skip+shown<total) printf(" next=%u",skip+shown);
        else printf(" next=end");
        putchar('\n');
    } else printf("MATCHES shown=%u total=%u\n",shown,total);
}
static void help(void) {
    puts("Kern8 Home | N note, P pinned memory, T open task, D done, R source\n"
         "note KEY TEXT | pin KEY TEXT | task KEY TEXT | done KEY | open KEY\n"
         "get KEY | find TEXT | list | tasks | update KEY TEXT | delete KEY | snapshot | restore\n"
         "rename OLD NEW | rename-source OLD NEW | remove-source PREFIX | promote KEY | unpin KEY\n"
         "done-many KEY[,KEY] | open-many KEY[,KEY] (max 8)\n"
         "calc 17 * 23 | status | raw TEXT | ask TEXT | agent TEXT | reset\n"
         "budget TEXT | complete LIMIT TEXT (1-256)\n"
         "ask-budget QUESTION | ask-limit LIMIT QUESTION (1-96) | agent-fit QUESTION\n"
         "capacity | progress [TEXT] | browse all|notes|pins|tasks|todo|done|sources OFFSET [TEXT]\n"
         "documents OFFSET | document PREFIX OFFSET | document-around KEY RADIUS\n"
         "recall TERMS | research TERMS | QUESTION\n"
         "recall-source PREFIX TERMS | research-source PREFIX TERMS | QUESTION\n"
         "recall-page OFFSET TERMS | recall-source-page PREFIX OFFSET TERMS\n"
         "based KEY[,KEY,KEY] QUESTION | accept | reject | help | quit");
}
static int command(char *s) {
    char *arg=strchr(s,' ');
    if (arg) *arg++=0;
    else arg=s+strlen(s);
    char out[OUT];
    if (!strcmp(s,"accept") && !*arg && *pending) {
        int ok=edit(pending[0]=='N'?"note":"task",pending+5);
        pending[0]=0;
        puts(ok?"OK accepted":"ERR proposal");
        return 1;
    }
    pending[0]=0;
    if (!strcmp(s,"quit") && !*arg) return 0;
    if (!strcmp(s,"help")) help();
    else if (!strcmp(s,"status"))
        printf("HOME used=%u/%d model=%s ctx=%u kv=%u kv_bytes=%" PRIu64 " ram_bytes=%" PRIu64 "\n",
               data.count,CAP,engine?"loaded":"none",mem.context,mem.kv,mem.kv_bytes,mem.host_required_bytes);
    else if (!strcmp(s,"reject")) puts("OK discarded");
    else if (!strcmp(s,"reset")) {
        clear_context();
        puts("OK context cleared");
    } else if (!strcmp(s,"snapshot") && !*arg) puts(save("snapshot",&data)?"OK snapshot":"ERR snapshot");
    else if ((!strcmp(s,"list") || !strcmp(s,"tasks")) && !*arg) {
        query(s,arg,out);puts(out);
    } else if ((!strcmp(s,"find") || !strcmp(s,"get")) && *arg) {
        query(s,arg,out);puts(out);
    } else if (!strcmp(s,"calc")) puts(calc(arg,out)?out:"ERR calculation");
    else if (!strcmp(s,"capacity") && !*arg) capacity("CAPACITY");
    else if (!strcmp(s,"progress")) progress(arg);
    else if (!strcmp(s,"browse")) browse(arg);
    else if (!strcmp(s,"documents")) documents(arg);
    else if (!strcmp(s,"document")) document(arg);
    else if (!strcmp(s,"document-around")) document_around(arg);
    else if (!strcmp(s,"recall") || !strcmp(s,"research")) recall(arg,!strcmp(s,"research"),0,0);
    else if (!strcmp(s,"recall-source") || !strcmp(s,"research-source")) recall(arg,!strcmp(s,"research-source"),1,0);
    else if (!strcmp(s,"recall-page") || !strcmp(s,"recall-source-page")) recall(arg,0,!strcmp(s,"recall-source-page"),1);
    else if (!strcmp(s,"based")) based(arg);
    else if (!strcmp(s,"budget")) budget(arg);
    else if (!strcmp(s,"complete")) complete(arg);
    else if (!strcmp(s,"raw") && *arg) infer(arg,8,0,0);
    else if (!strcmp(s,"ask-budget")) ask_budget(arg);
    else if (!strcmp(s,"ask-limit")) {
        unsigned limit;
        const char *question=completion_args(arg,96,&limit);
        if (!question) puts("ERR ask-limit LIMIT QUESTION (1-96)");
        else ask(question,0,limit,0);
    }
    else if (!strcmp(s,"agent-fit") && *arg) ask(arg,1,96,2);
    else if ((!strcmp(s,"ask") || !strcmp(s,"agent")) && *arg) ask(arg,!strcmp(s,"agent"),96,0);
    else if (edit(s,arg)) {
        puts("OK saved");
    } else puts("ERR command or storage");
    return 1;
}
#ifndef HOME_TEST
int main(int argc,char **argv) {
    /* Audit a standalone backup independently of any workspace. The OS
       launcher verifies the digest of a bounded private copy first. */
    if (argc==3 && !strcmp(argv[1],"audit")) {
        if (argv[2][0]!='/' || !load_book(argv[2],&data,0) || !data.count) {
            fputs("Invalid workspace backup\n",stderr);
            return 2;
        }
        capacity("BACKUP");
        return 0;
    }
    int plan=argc==5 && (!strcmp(argv[2],"plan-ingest") || !strcmp(argv[2],"plan-replace-source"));
    if ((argc!=2 && argc!=4 && !(argc==5 && (plan || !strcmp(argv[2],"ingest") || !strcmp(argv[2],"replace-source")))) || !key_ok(argv[1])) return 2;
    umask(077);
    int recovery=argc==4 && !strcmp(argv[2],"recover");
    int task_export=argc==4 && !strcmp(argv[2],"export-tasks");
    int exporting=argc==4 && (!strcmp(argv[2],"export") || task_export);
    int comparing=argc==4 && !strcmp(argv[2],"compare");
    int task_batch=argc==4 && (!strcmp(argv[2],"ingest-tasks") || !strcmp(argv[2],"plan-tasks"));
    if (!recovery && !exporting && !plan && !comparing && !task_batch) {
        if (!mkdir(argv[1],0700)) sync_directory(open(".",O_RDONLY|O_DIRECTORY));
        else if (errno!=EEXIST) return 2;
    }
    int dir=open(argv[1],O_DIRECTORY|O_NOFOLLOW|O_RDONLY);
    if (dir<0 || flock(dir,LOCK_EX|LOCK_NB) || fchdir(dir) ||
        !load_book(recovery?"snapshot":"state",&data,!recovery)) {
        fputs("Workspace unavailable, busy or corrupt\n",stderr);return 2;
    }
    if (argc==5) return ingest(argv[3],argv[4],!strcmp(argv[2],"replace-source") || !strcmp(argv[2],"plan-replace-source"),plan);
    if (task_batch) return ingest_tasks(argv[3],!strcmp(argv[2],"plan-tasks"));
    if (comparing) {
        book backup={0};
        if (argv[3][0]!='/' || !load_book(argv[3],&backup,0) || !backup.count) {
            fputs("Invalid workspace backup\n",stderr);
            return 2;
        }
        unsigned added=0,removed=0,changed=0,identical=0;
        for (unsigned i=0;i<backup.count;++i) {
            const item *r=&backup.entries[i];
            int old=lookup(&data,r->key);
            if (old<0) ++added;
            else if (data.entries[old].kind!=r->kind || strcmp(data.entries[old].text,r->text)) ++changed;
            else ++identical;
        }
        for (unsigned i=0;i<data.count;++i)
            if (lookup(&backup,data.entries[i].key)<0) ++removed;
        printf("BACKUP COMPARE current=%u backup=%u added=%u removed=%u changed=%u identical=%u\n",
               data.count,backup.count,added,removed,changed,identical);
        return 0;
    }
    if (exporting || recovery) return export_book(argv[3],&data,task_export);
    if (argc==4 && !strcmp(argv[2],"import")) {
        if (argv[3][0]!='/' || data.count || !load_book(argv[3],&data,0) ||
            !data.count || !save("state",&data)) return 2;
        printf("Imported %u records\n",data.count);
        return 0;
    }
    if (argc==4) {
        const char *end;
        long long mib;
        if (argv[2][0]!='/' || !number(argv[3],&mib,&end) || *end || mib<1 || mib>1048576) return 2;
        /* Keep the stack tokenizer buffer bounded by CTX, but allow a smaller
           resident context for an operator's measured memory budget. */
        unsigned context=CTX;
        const char *ctx=getenv("K8_HOME_CTX");
        if (ctx) {
            long long requested;
            if (!*ctx || *ctx=='0' || ctx[strspn(ctx,"0123456789")] ||
                !number(ctx,&requested,&end) || *end || requested<128 || requested>CTX) {
                fputs("Home context must be a canonical integer from 128 to 2048\n",stderr);
                return 2;
            }
            context=(unsigned)requested;
        }
        k8n_config cfg={sizeof cfg,context,0,0,K8N_AUTO,0,0};
        const char *kv=getenv("K8_HOME_KV");
        if (kv && !strcmp(kv,"q4")) cfg.kv=K8N_Q4;
        else if (kv && *kv) return 2;
        k8n_limits limits={.size=sizeof limits,.ram_bytes=(uint64_t)mib<<20};
        int rc=k8n_open_limited(argv[2],&cfg,&limits,&mem,&engine);
        if (rc) {fprintf(stderr,"Model admission failed (%d)\n",rc);return rc;}
    }
    printf("Kern8 Home [%s] | help for commands\n",argv[1]);
    char buf[LINE];
    for (;;) {
        if (isatty(0)) fputs("home> ",stdout);
        fflush(stdout);
        int rc=line(stdin,buf,sizeof buf,NULL);
        if (!rc) break;
        if (rc<0) {
            pending[0]=0;
            puts("ERR invalid input");
            if (ferror(stdin)) {k8n_close(engine);return 1;}
        } else if (!command(buf)) break;
    }
    k8n_close(engine);
    close(dir);
    return 0;
}
#endif
