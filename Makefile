CC ?= cc
CFLAGS ?= -O2 -std=c17 -Wall -Wextra -Wpedantic
CPPFLAGS += -Iinclude
CJSON_FLAGS ?= -I/usr/include/cjson
CJSON_LIBS ?= -lcjson
.PHONY: all clean test integration
all: k8demo k8probe k8
k8demo: src/demo.c src/queue.c include/k8_queue.h
	$(CC) $(CPPFLAGS) $(CFLAGS) src/demo.c src/queue.c -o $@
k8: src/main.c src/plan.c include/k8_plan.h
	$(CC) $(CPPFLAGS) $(CFLAGS) src/main.c src/plan.c -o $@
k8local: src/local.c src/json_text.h src/queue.c include/k8_queue.h
	$(CC) $(CPPFLAGS) $(CJSON_FLAGS) $(CFLAGS) src/local.c src/queue.c -lcurl $(CJSON_LIBS) -o $@
k8probe: src/probe.c src/plan.c include/k8_plan.h
	$(CC) $(CPPFLAGS) $(CFLAGS) src/probe.c src/plan.c -ldl -o $@
libkern8.so: src/queue.c src/plan.c include/k8_queue.h include/k8_plan.h
	$(CC) $(CPPFLAGS) $(CFLAGS) -shared -fPIC src/queue.c src/plan.c -o $@
test: all
	$(CC) $(CPPFLAGS) $(CFLAGS) src/plan.c tests/test_plan.c -o test_plan
	$(CC) $(CPPFLAGS) $(CFLAGS) src/queue.c tests/test_queue.c -o test_queue
	./test_plan
	./test_queue
	$(CC) $(CPPFLAGS) $(CFLAGS) src/queue.c tests/test_robust.c -o test_robust
	./test_robust
	./k8demo
	CC="$(CC)" python3 tests/check_probe.py
	python3 tests/test_routing.py
integration: k8local libkern8.so libk8live.so test_live
	./test_live
	python3 tests/check.py
	python3 tests/service.py
	python3 tests/agents.py
	python3 tests/sessions.py
	python3 tests/node.py
clean:
	rm -f k8home k8lite-cuda $(CUDA_OBJ) k8native k8lite libk8native.so libk8lite.so test_live libk8live.so test_robust test_plan test_queue k8demo k8 k8probe k8local libkern8.so

LIVE_SRC = src/backend.c src/live.c src/queue.c
LIVE_HDR = src/json_text.h include/k8_live.h include/k8_queue.h
libk8live.so: $(LIVE_SRC) $(LIVE_HDR)
	$(CC) $(CPPFLAGS) $(CJSON_FLAGS) $(CFLAGS) -shared -fPIC $(LIVE_SRC) -lcurl $(CJSON_LIBS) -o $@
test_live: tests/test_live.c $(LIVE_SRC) $(LIVE_HDR)
	$(CC) $(CPPFLAGS) $(CJSON_FLAGS) $(CFLAGS) tests/test_live.c $(LIVE_SRC) -lcurl $(CJSON_LIBS) -o $@

LLAMA_INC ?= sdk
LLAMA_LIB ?= engine
NATIVE_FLAGS = -Iinclude -Inative -isystem $(LLAMA_INC)
NATIVE_LIBS = -L$(LLAMA_LIB) -lllama -lggml -lggml-base -lm
NATIVE_HDR = include/k8_engine.h native/internal.h
k8native: native/cli.c native/core.c native/llama.c $(NATIVE_HDR)
	$(CC) $(NATIVE_FLAGS) $(CFLAGS) $(filter %.c,$^) $(NATIVE_LIBS) -o $@
libk8native.so: native/core.c native/llama.c $(NATIVE_HDR)
	$(CC) $(NATIVE_FLAGS) $(CFLAGS) -fPIC -shared $(filter %.c,$^) $(NATIVE_LIBS) -o $@

LITE_SRC = native/core.c native/lite.c native/gguf.c native/spm.c native/math.c native/workers.c
k8lite: native/cli.c $(LITE_SRC) $(NATIVE_HDR) native/lite.h native/kblocks.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(filter %.c,$^) -pthread -lm -o $@
libk8lite.so: $(LITE_SRC) $(NATIVE_HDR) native/lite.h native/kblocks.h
	$(CC) $(CPPFLAGS) $(CFLAGS) -fPIC -shared $(filter %.c,$^) -pthread -lm -o $@

NVCC ?= nvcc
CUDA_ARCH ?= sm_75
CUDA_OBJ = $(LITE_SRC:.c=.cuda.o) native/cli.cuda.o
native/%.cuda.o: native/%.c $(NATIVE_HDR) native/lite.h native/kblocks.h
	$(CC) $(CPPFLAGS) $(CFLAGS) -DK8_CUDA -c $< -o $@
k8lite-cuda: native/kernels.cu $(CUDA_OBJ) native/lite.h native/kblocks.h
	$(NVCC) -std=c++17 -arch=$(CUDA_ARCH) -O3 -DK8_CUDA -Iinclude $< $(CUDA_OBJ) -Xcompiler -pthread -o $@

# POSIX local workspace, same sources as the RAM guest.
k8home: os/home.c $(LITE_SRC) $(NATIVE_HDR) native/lite.h native/kblocks.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(filter %.c,$^) -pthread -lm -o $@
