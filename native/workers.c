/* Each instance owns a persistent team. Only the owner dispatches work.
   Splitting rows keeps the dot-product order identical at any team size. */
#include "lite.h"
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <process.h>
typedef CRITICAL_SECTION mutex;
typedef CONDITION_VARIABLE condition;
typedef HANDLE thread;
#define WORKER unsigned __stdcall
#define lock EnterCriticalSection
#define unlock LeaveCriticalSection
#define wake_all WakeAllConditionVariable
#define wake_one WakeConditionVariable
#define sleep_on(c,m) SleepConditionVariableCS(c,m,INFINITE)
#else
#include <pthread.h>
#include <unistd.h>
typedef pthread_mutex_t mutex;
typedef pthread_cond_t condition;
typedef pthread_t thread;
#define WORKER void *
#define lock pthread_mutex_lock
#define unlock pthread_mutex_unlock
#define wake_all pthread_cond_broadcast
#define wake_one pthread_cond_signal
#define sleep_on pthread_cond_wait
#endif

typedef struct {
    struct team *owner;
    unsigned index;
    thread handle;
} lane;
struct team {
    mutex guard;
    condition start,done;
    unsigned count,created,epoch,pending,stop;
    const matrix *weights;
    const float *input;
    float *output;
    lane workers[63];
};

static void compute(struct team *t,unsigned index) {
    matrix w=*t->weights;
    unsigned first=w.rows*index/t->count;
    w.rows=w.rows*(index+1)/t->count-first;
    w.p+=w.stride*first;
    lite_matvec(&w,t->input,t->output+first);
}
static WORKER worker_main(void *arg) {
    lane *worker=arg;
    struct team *t=worker->owner;
    unsigned seen=0;
    lock(&t->guard);
    for (;;) {
        while (!t->stop && seen==t->epoch) sleep_on(&t->start,&t->guard);
        if (t->stop) break;
        seen=t->epoch;
        unlock(&t->guard);
        compute(t,worker->index);
        lock(&t->guard);
        if (!--t->pending) wake_one(&t->done);
    }
    unlock(&t->guard);
    return 0;
}
void lite_join(struct team *t) {
    if (!t) return;
    lock(&t->guard);
    t->stop=1;
    wake_all(&t->start);
    unlock(&t->guard);
    for (unsigned i=0;i<t->created;++i) {
#ifdef _WIN32
        WaitForSingleObject(t->workers[i].handle,INFINITE);
        CloseHandle(t->workers[i].handle);
#else
        pthread_join(t->workers[i].handle,NULL);
#endif
    }
#ifdef _WIN32
    DeleteCriticalSection(&t->guard);
#else
    pthread_cond_destroy(&t->start);
    pthread_cond_destroy(&t->done);
    pthread_mutex_destroy(&t->guard);
#endif
    free(t);
}
unsigned lite_auto_threads(unsigned dim) {
    if (dim<512) return 1;
#ifdef _WIN32
    SYSTEM_INFO sys;
    GetSystemInfo(&sys);
    long n=(long)sys.dwNumberOfProcessors;
#else
    long n=sysconf(_SC_NPROCESSORS_ONLN);
#endif
    return n<2 ? 1 : n>4 ? 4 : (unsigned)n;
}
size_t lite_team_bytes(unsigned n) { return n>1 ? sizeof(struct team) : 0; }
struct team *lite_team(unsigned n) {
    if (n<2 || n>64) return NULL;
    struct team *t=calloc(1,sizeof *t);
    if (!t) return NULL;
    t->count=n;
#ifdef _WIN32
    InitializeCriticalSection(&t->guard);
    InitializeConditionVariable(&t->start);
    InitializeConditionVariable(&t->done);
#else
    if (pthread_mutex_init(&t->guard,NULL)) {free(t);return NULL;}
    if (pthread_cond_init(&t->start,NULL)) {
        pthread_mutex_destroy(&t->guard);free(t);return NULL;
    }
    if (pthread_cond_init(&t->done,NULL)) {
        pthread_cond_destroy(&t->start);pthread_mutex_destroy(&t->guard);free(t);return NULL;
    }
#endif
    for (unsigned i=1;i<n;++i) {
        lane *w=&t->workers[i-1];
        w->owner=t;
        w->index=i;
#ifdef _WIN32
        w->handle=(HANDLE)_beginthreadex(NULL,0,worker_main,w,0,NULL);
        if (!w->handle) {lite_join(t);return NULL;}
#else
        if (pthread_create(&w->handle,NULL,worker_main,w)) {lite_join(t);return NULL;}
#endif
        t->created++;
    }
    return t;
}
void lite_project(struct team *t,const matrix *w,const float *x,float *out) {
    if (!t || w->rows<t->count || (uint64_t)w->rows*w->cols<131072) {
        lite_matvec(w,x,out);
        return;
    }
    lock(&t->guard);
    t->weights=w;t->input=x;t->output=out;
    t->pending=t->count-1;
    ++t->epoch;
    wake_all(&t->start);
    unlock(&t->guard);
    compute(t,0);
    lock(&t->guard);
    while (t->pending) sleep_on(&t->done,&t->guard);
    unlock(&t->guard);
}
