#!/bin/sh
set -eu
exe="$(dirname "$0")/k8lite"
model="${1:-tiny.gguf}"
if [ "$model" = --download ]; then
    model="$(mktemp)"
    trap 'rm -f -- "$model"' EXIT
    curl -fsSL --retry 3 --max-time 90 https://huggingface.co/ggml-org/models-moved/resolve/7ae2acaf51ef0706af00804d8fdd6ae9e70829ae/tinyllamas/stories260K.gguf -o "$model"
fi
digest="$(sha256sum < "$model")"
test "$digest" = '047bf46455a544931cff6fef14d7910154c56afbc23ab1c5e56a72e69912c04b  -' || { echo 'Expected stories260K.gguf' >&2; exit 1; }
prompt='Once upon a time'
reference='432 383 286 261 376 298 315 421 395 317 426 338 401 396 267 337 410 408 419 292'
for mode in full q8 q4; do
    lines="$("$exe" "$model" --kv "$mode" --tokens 20 --ids "$prompt" "$prompt")"
    test "$(printf '%s\n' "$lines" | sed 's/ *$//')" = "$(printf '%s\n' "$reference" "$reference")" || exit 1
done
long="$(yes "$prompt" | head -18 | paste -sd ' ' -)"
plain="$("$exe" "$model" --kv q4 --ids --tokens 20 "$long")"
draft="$("$exe" "$model" --kv q4 --ids --tokens 20 --draft 8 "$long")"
test -n "$plain" && test "$plain" = "$draft" || exit 1
echo 'Kern8 Lite OK (CPU, full, Q8, Q4, draft)'
