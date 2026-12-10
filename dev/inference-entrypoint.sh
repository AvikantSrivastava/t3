#!/bin/sh
# Usage: t3-node <llama-server model args>
set -e

mkdir -p "${SLOT_SAVE_PATH:=/var/lib/t3/slots}"

llama-server \
    --host 127.0.0.1 \
    --port "${ENGINE_PORT:-8000}" \
    --metrics \
    --slot-save-path "$SLOT_SAVE_PATH" \
    "$@" &

exec agent
