# t3
Talk of the Token

Peer-to-peer LLM serving. Each pod runs a llama.cpp engine and, beside it, the
T3 agent, which:

1. **gossips** membership and worker load with every other agent (SWIM),
2. **routes** queries to the best worker using that state (heuristic now,
   hybrid heuristic + semantic later),
3. **checkpoints** the local engine's KV cache via llama.cpp's slot API
   (shared KV store later).

A separate gateway round-robins clients across ready agents.

## Layout

Domain-driven: each bounded context has `domain/` (pure rules), `application/`
(use cases) and `infrastructure/` (HTTP, models). See [AGENTS.md](AGENTS.md).

```
src/t3/
  gossip/          SWIM membership and failure detection
  routing/         choose the worker for a query
  checkpointing/   KV-cache save/restore
  agent/           the sidecar process that composes them
  gateway/         separate round-robin gateway service
```

## Run

```sh
uv sync                                    # gossip-only agent, gateway, tests
uv sync --extra routing                    # + torch/transformers for routing
uv run t3-agent                            # configured by env, see agent/config.py
uv run uvicorn t3.gateway.main:app --port 7000
uv run pytest -q
```

Build the agent image:

```sh
docker build -t t3-agent:latest .
```

Try gossip locally with 3 agents and fake engines (`compose/dev.compose.yml`):

```sh
docker compose -f compose/dev.compose.yml up --build -d
curl -s localhost:19001/swim/members
docker compose -f compose/dev.compose.yml stop agent-3   # goes suspect, then dead
docker compose -f compose/dev.compose.yml down
```
