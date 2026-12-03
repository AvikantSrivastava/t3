# T3 gateway

Copy the `gateway/` folder and `tests/test_gateway.py` into the existing repository. Run from the repository root. No changes to the peer-node files or Docker are included. This is a separate FastAPI service; it requires no classifier or GPU.

## Configure and start

Use Python 3.10+. Install `python -m pip install -r gateway/requirements.txt`. Set deployment environment variables as shown in `gateway/.env.example`. The example is not automatically loaded. Use a distinct random `GATEWAY_API_TOKEN` for clients and the same `ROUTER_API_TOKEN` as the peer services. Generate secrets with `python -c 'import secrets; print(secrets.token_urlsafe(32))'`. Do not commit secrets. Use private networking and TLS or equivalent protected transport. The gateway is a trusted internal baseline, not a public multi-tenant service.

Start one gateway process: `python -m uvicorn gateway.main:app --host 0.0.0.0 --port 7000`. The round-robin index is process-local. Peer Python services must be reachable on their configured router ports (example 9000), not llama-server ports (8000). Actual hostnames/ports depend on deployment.

```sh
curl -X POST http://localhost:7000/query \
  -H "Authorization: Bearer $GATEWAY_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"text":"What is Kafka?"}'
```

## Request flow

Gateway `main.py` receives text -> `GatewayRouter.route_request(text)` -> `select_proxy()` reserves a round-robin starting index -> `check_proxy_ready()` calls peer `GET /ready` with the internal bearer token -> returns `selected_proxy` URL -> `send_request()` calls peer `POST /route` with `{"text": text}` -> peer returns `{"answer": "..."}` -> gateway returns answer.

The existing peer service decides complexity and selects the actual inference worker. The gateway never chooses model type, scrapes llama.cpp metrics or receives gossip snapshots. Each node's `/ready` is a readiness check for fresh remote workers, not a guarantee that every model class is available.

The cursor advances once per request, and probes skip unavailable peers. Distribution can be uneven when some peers are unavailable. The lock protects the index, not HTTP; independent requests can proceed concurrently. If no ready proxy exists, return 503. If the selected proxy responds 503, propagate 503; other upstream failures return 502. Do not automatically retry a POST that may already have started inference. HTTP timeouts are per connection/read operation, not a global request deadline. Health checks are sequential, on demand, not cached. `/health` reports gateway process liveness only.

## Tests and limits

`python -m pip install pytest httpx` then `python -m pytest -q tests/test_gateway.py`.
Tests mock upstream HTTP calls; actual deployment is unverified. Dependency ranges should be resolved/locked in team CI. This non-streaming baseline does not include request IDs, persistent assignment tracking, streaming/token offsets, hot-switch failover, rate limiting or multi-replica coordination. Add those with the team before exposing the service publicly or claiming production readiness.
