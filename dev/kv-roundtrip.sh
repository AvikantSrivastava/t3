#!/usr/bin/env bash
# One KV-cache checkpoint round trip against the dev-inference stack, timed:
# cold prompt on node-1, checkpoint, restore onto node-2, warm prompt on node-2,
# cold baseline on node-3. For many prompts and medians use `uv run kvbench`.
#
# Usage: dev/kv-roundtrip.sh [chars]   (default 20000, ~5k tokens)
set -euo pipefail

cd "$(dirname "$0")/.."
CHARS=${1:-20000}
COMPOSE=${COMPOSE:-compose/dev-inference.compose.yml}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

cat src/t3/*/*.py src/t3/*/*/*.py | head -c "$CHARS" \
  | jq -Rs '{messages:[{role:"user",content:("Summarize this code:\n\n" + .)}], max_tokens:64}' \
  > "$work/prompt.json"

# label, engine URL: time a completion, print the engine's prompt timings
ask() {
  curl -sS --fail-with-body -o "$work/out.json" -w "$1  wall=%{time_total}s\n" \
    "$2/v1/chat/completions" -d @"$work/prompt.json"
  jq -c '.timings | {cache_n, prompt_n, prompt_ms, predicted_ms}' "$work/out.json"
}

# label, agent URL, [JSON body]: time a POST, print the response
post() {
  curl -sS --fail-with-body -o "$work/out.json" -w "$1  wall=%{time_total}s\n" -X POST "$2" \
    -H 'content-type: application/json' -d "${3:-"{}"}"
  jq -c . "$work/out.json"
}

# Empty slot 0 everywhere so reruns start cold
for port in 4001 4002 4003; do
  curl -sS --fail-with-body -o /dev/null -X POST "localhost:$port/slots/0?action=erase"
done

ask  "node-1 cold   " localhost:4001
post "checkpoint    " localhost:19001/checkpoints/slots/0
post "restore→node-2" localhost:19002/checkpoints/slots/0/restore '{"node":"node-1"}'
ask  "node-2 warm   " localhost:4002
ask  "node-3 cold   " localhost:4003
docker compose -f "$COMPOSE" exec bastion ls -lh /var/lib/t3/blobs/kv-cache
