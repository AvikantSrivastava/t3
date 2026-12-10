#!/usr/bin/env bash
# Keep questions running through the gateway, and watch every node.
# Usage: dev/chatter.sh [questions at once]   (default 3; Ctrl-C stops both)
set -euo pipefail

cd "$(dirname "$0")/.."

table() {
  # Any agent can answer, and one of them may be dead
  for port in 19001 19002 19003 19004 19005 19006; do
    cluster=$(curl -sf -m 1 "localhost:$port/cluster/metrics") && break
  done

  jq -r '.nodes[] | (.engine_metrics // {}) as $m | [
      .node_id, .status, .model_type,
      ($m.requests_processing // "-"), ($m.requests_deferred // "-"),
      ($m.tokens_predicted_total // "-"),
      (if ($m.tokens_predicted_seconds_total // 0) > 0
       then ($m.tokens_predicted_total / $m.tokens_predicted_seconds_total | round) else "-" end),
      ($m.prompt_tokens_total // "-"), ($m.prompt_tokens_cached_total // "-"), ($m.n_tokens_max // "-")
    ] | @tsv' <<<"$cluster" | sed 's/\.0//g' |
    column -t -N NODE,STATUS,MODEL,BUSY,QUEUED,GENERATED,TOK/S,PROMPT,CACHED,LONGEST

  echo
  tail -n 1 "$1"
}

if [ "${1:-}" = table ]; then
  table "$2"
  exit
fi

logs=$(mktemp -d)
nodes=()
for ((i = 0; i < ${1:-3}; i++)); do nodes+=("${GATEWAY:-localhost:7000}"); done

shuf dev/queries.jsonl >"$logs/questions.jsonl"
PYTHONUNBUFFERED=1 uv run chatter --from-file "$logs/questions.jsonl" --nodes "${nodes[@]}" \
  --max-tokens 4000 --out "$logs/answers.jsonl" >"$logs/chatter.log" 2>&1 &
trap 'kill $! 2>/dev/null || true; echo "Answers: $logs/answers.jsonl"' EXIT

watch -n 1 "dev/chatter.sh table $logs/chatter.log"
