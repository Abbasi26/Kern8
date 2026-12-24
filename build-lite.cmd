@echo off
setlocal
set "sources=native\core.c native\lite.c native\gguf.c native\spm.c native\math.c native\workers.c"
cl /nologo /O2 /MT /std:c17 /W4 /Iinclude %sources% native\cli.c /Fe:k8lite.exe || exit /b 1
cl /nologo /O2 /MT /std:c17 /W4 /Iinclude /LD %sources% /Fe:k8lite.dll /link /EXPORT:k8n_abi /EXPORT:k8n_plan /EXPORT:k8n_open_limited /EXPORT:k8n_open /EXPORT:k8n_close /EXPORT:k8n_describe /EXPORT:k8n_tokenize /EXPORT:k8n_generate /EXPORT:k8n_reset || exit /b 1
