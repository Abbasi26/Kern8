"""Instrument actual Lite CLI math calls on Linux with the pinned Tiny fixture.
Run from the repository root: python3 tests/rope_calls.py tiny.gguf
Requires a C compiler and a linker supporting --wrap (GNU ld/lld).
"""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

wrapper = r"""
#include <stdio.h>
#include <stdlib.h>
static unsigned long p,s,c;
float __real_powf(float,float);
float __real_sinf(float);
float __real_cosf(float);
float __wrap_powf(float x,float y){++p;return __real_powf(x,y);}
float __wrap_sinf(float x){++s;return __real_sinf(x);}
float __wrap_cosf(float x){++c;return __real_cosf(x);}
static void report(void){fprintf(stderr,"RoPE calls %lu %lu %lu\n",p,s,c);}
__attribute__((constructor)) static void register_report(void){atexit(report);}
"""
with tempfile.TemporaryDirectory() as work:
    src = Path(work)/"count.c"
    exe = Path(work)/"lite"
    src.write_text(wrapper)
    subprocess.run([os.environ.get("CC", "cc"), "-Iinclude", "-O2", "-std=c17",
                    "-Wall", "-Wextra", "-Wpedantic", "-Werror",
                    "-fno-builtin-powf", "-fno-builtin-sinf", "-fno-builtin-cosf",
                    *[f"native/{name}.c" for name in
                      ("cli","core","lite","gguf","spm","math","workers")],
                    src, "-Wl,--wrap=powf,--wrap=sinf,--wrap=cosf", "-pthread", "-lm",
                    "-o", exe], check=True)
    p = subprocess.run([exe, sys.argv[1], "--threads", "1", "--ids", "--tokens",
                        "20", "--ram-mib", "2", "Once upon a time"],
                       check=True, capture_output=True, text=True, timeout=30)
    assert p.stdout.strip() == ("432 383 286 261 376 298 315 421 395 317 "
                               "426 338 401 396 267 337 410 408 419 292")
    count = p.stderr.splitlines()[-1]
    # Tiny has width 8 and 5 layers; 5 prompt + 19 subsequent tokens
    # are evaluated. Four frequencies at open, 4 sin/cos per position.
    assert count == "RoPE calls 4 96 96", count
    print(count)
