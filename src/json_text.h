#ifndef K8_JSON_TEXT_H
#define K8_JSON_TEXT_H
#include <string.h>

/* cJSON stores strings as C strings. Reject decoded NUL but consume each
   escaped backslash as one pair so literal JSON examples survive. */
static int k8_json_has_nul(const char *s) {
    for (; *s; ++s) {
        if (*s!='\\') continue;
        ++s;
        if (!*s) break;
        if (!strncmp(s,"u0000",5)) return 1;
    }
    return 0;
}
#endif
