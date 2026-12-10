# T3 gateway

Lives in `src/t3/gateway/`. Run from the repository root. No changes to the peer-node files or Docker are included. This is a separate FastAPI service; it requires no classifier or GPU.

## Configure and start

Use Python 3.14+. Install with `uv sync` (the gateway needs no `routing` extra). Set deployment environment variables as shown in `src/t3/gateway/.env.example`. The example is not automatically loaded. There is no authentication yet, for clients or between the gateway and agents: run it only on a private network. The gateway is a trusted internal baseline, not a public multi-tenant service.

Start one gateway process: `uv run gateway` (`GATEWAY_PORT` defaults to 7000). The round-robin index is process-local. Peer Python services must be reachable on their configured router ports (example 9000), not llama-server ports (8000). Actual hostnames/ports depend on deployment.

```sh
curl -X POST http://localhost:7000/query \
  -H 'Content-Type: application/json' \
  -d '{"text":"What is Kafka?"}'
```

## Request flow

Gateway `main.py` receives text -> `GatewayRouter.route_request(text)` -> `select_proxy()` reserves a round-robin starting index -> `is_proxy_ready()` calls peer `GET /ready` -> returns the proxy URL -> `send_request()` calls peer `POST /route` with the client's JSON plus the gateway's `request_id` and `resume` (also accepted at the gateway's own `POST /route`) -> peer returns `{"answer": "..."}` -> gateway returns answer.

The existing peer service decides complexity and selects the actual inference worker. The gateway never chooses model type, scrapes llama.cpp metrics or receives gossip snapshots. Each node's `/ready` is a readiness check for fresh remote workers, not a guarantee that every model class is available.

The cursor advances once per request, and probes skip unavailable peers. Distribution can be uneven when some peers are unavailable. The lock protects the index, not HTTP; independent requests can proceed concurrently. If no ready proxy exists, return 503. If the selected proxy responds 503, or its connection is lost, the same request goes to another proxy with the same `request_id` (and `resume: true` after a lost connection, so the new proxy attaches to the running answer instead of starting a second one). Each proxy is tried once; other upstream failures return 502. HTTP timeouts are per connection/read operation, not a global request deadline. Health checks are sequential, on demand, not cached. `/health` reports gateway process liveness only.

## Tests and limits

`uv sync` installs pytest and httpx (dev group); run `uv run pytest -q`.
Tests mock upstream HTTP calls; actual deployment is unverified. Dependencies are locked in `uv.lock`. This non-streaming baseline does not include persistent assignment tracking, streaming/token offsets, rate limiting or multi-replica coordination. Add those with the team before exposing the service publicly or claiming production readiness.
