#!/usr/bin/env bash
# Send random easy and hard questions through the gateway and show who handled each.
# Usage: dev/gateway-test.sh [questions]   (default 10, max 40; GATEWAY=http://host:port)
set -euo pipefail

cd "$(dirname "$0")"
GATEWAY=${GATEWAY:-http://localhost:7000}
sent=0 failures=0 as_expected=0

printf '%-5s %-10s %-8s %-8s %-6s %-7s %-5s %s\n' KIND COMPLEXITY PROXY WORKER MODEL TOKENS SECS QUESTION

while read -r line; do
  kind=$(jq -r .kind <<<"$line")
  question=$(jq -r .prompt <<<"$line")
  sent=$((sent + 1))
  started=$SECONDS

  body=$(jq -n --arg text "$question" '{text: $text}' |
    curl -sS --fail-with-body --max-time 600 "$GATEWAY/query" -H 'content-type: application/json' -d @-) ||
    { echo "FAILED: $question: $body"; failures=$((failures + 1)); continue; }

  read -r complexity proxy worker model tokens < <(
    jq -r '[.complexity, .proxy, .worker, .model_type, .answer_tokens] | join(" ")' <<<"$body")
  printf '%-5s %-10s %-8s %-8s %-6s %-7s %-5s %s\n' "$kind" "$complexity" "$proxy" "$worker" \
    "$model" "$tokens" "$((SECONDS - started))" "${question:0:60}"

  case $kind/$model in easy/small | hard/large) as_expected=$((as_expected + 1)) ;; esac

  if [ "$proxy" = "$worker" ]; then
    echo "FAILED: $proxy was both proxy and worker"
    failures=$((failures + 1))
  fi
done < <(shuf -n "${1:-10}" queries.jsonl)

echo "Easy to small, hard to large: $as_expected of $sent"
[ "$failures" -eq 0 ] && echo "PASS" || { echo "$failures FAILED"; exit 1; }
