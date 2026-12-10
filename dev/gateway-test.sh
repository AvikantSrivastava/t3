#!/usr/bin/env bash
# Send easy and hard questions through the gateway and show who handled each.
# Usage: dev/gateway-test.sh [rounds]   (default 3; GATEWAY=http://host:port)
set -euo pipefail

GATEWAY=${GATEWAY:-http://localhost:7000}
failures=0

printf '%-10s %-8s %-8s %-6s %-7s %-6s %s\n' COMPLEXITY PROXY WORKER MODEL TOKENS SECS QUESTION

for ((round = 1; round <= ${1:-3}; round++)); do
  for question in "hi" "What is Kafka?" "Prove there are infinitely many primes, step by step"; do
    started=$SECONDS
    body=$(jq -n --arg text "$question" '{text: $text, max_tokens: 500}' |
      curl -sS --fail-with-body --max-time 600 "$GATEWAY/query" -H 'content-type: application/json' -d @-) ||
      { echo "FAILED: $question: $body"; failures=$((failures + 1)); continue; }

    read -r complexity proxy worker model tokens < <(
      jq -r '[.complexity, .proxy, .worker, .model_type, .answer_tokens] | join(" ")' <<<"$body")
    printf '%-10s %-8s %-8s %-6s %-7s %-6s %s\n' \
      "$complexity" "$proxy" "$worker" "$model" "$tokens" "$((SECONDS - started))" "$question"

    if [ "$proxy" = "$worker" ]; then
      echo "FAILED: $proxy was both proxy and worker"
      failures=$((failures + 1))
    fi
  done
done

[ "$failures" -eq 0 ] && echo "PASS" || { echo "$failures FAILED"; exit 1; }
