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
k8local: src/local.c src/queue.c include/k8_queue.h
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
integration: k8local libkern8.so
	python3 tests/check.py
clean:
	rm -f test_robust test_plan test_queue k8demo k8 k8probe k8local libkern8.so
