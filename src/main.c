#include "k8_plan.h"
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <errno.h>
#include <string.h>

static int read_number(const char *s, uint32_t *target) {
    if (!*s || s[strspn(s, "0123456789")]) return 0;
    errno = 0;
    const uintmax_t value = strtoumax(s, NULL, 10);
    if (errno || value > UINT32_MAX) return 0;
    *target = (uint32_t)value;
    return 1;
}

int main(int argc, char **argv) {
    k8_input in = {7168,4797,640,768,3584,512};
    uint32_t *fields[] = {&in.available,&in.weights,&in.scratch,&in.margin,
                          &in.prompt_tokens,&in.output_tokens};
    if (argc != 1 && argc != 7) {
        fputs("Usage: k8 [free_MiB weights_MiB scratch_MiB margin_MiB prompt output]\n",stderr);
        return K8_INVALID;
    }
    for (int i=1; i<argc; ++i) {
        if (!read_number(argv[i], fields[i-1])) {
            fputs("Expected unsigned 32-bit decimal integers.\n",stderr);
            return K8_INVALID;
        }
    }
    k8_result r;
    const k8_status rc = k8_plan(&in,&r);
    const char *names[] = {"candidate","no_room","context_limit","invalid"};
    printf("{\"status\":\"%s\",\"context\":%" PRIu32 ",\"kv_mib\":%" PRIu32
           ",\"required_mib\":%" PRIu64 ",\"spare_mib\":%" PRId64
           ",\"alternate_context\":%" PRIu32 ",\"alternate_spare_mib\":%" PRId64
           ",\"max_context\":%" PRIu32 "}\n",names[rc],r.context,r.kv_mib,
           r.required_mib,r.spare_mib,r.alternate_context,r.alternate_spare_mib,r.max_context);
    return (int)rc;
}
