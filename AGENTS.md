# AGENTS.md

Guidance for coding agents working in this repository.

## What this is

T3 ("Talk of the Token") is peer-to-peer LLM serving. Each pod runs a
llama.cpp engine (small or large model) and, beside it in the same pod, the
**T3 agent** (`src/t3/agent`). The agent has three capabilities:

1. **Gossip** (always on): SWIM-style exchange of membership and worker state
   (load, health) with every other agent.
2. **Routing** (`ROUTING_ENABLED`, default on): hybrid routing over the
   gossiped state, heuristics now and semantic signals later.
3. **KV-cache checkpointing** (`CHECKPOINTING_ENABLED`, default off): save and
   restore the local engine's KV cache through llama.cpp's slot API, later
   shipped to and from a shared KV store.

A separate gateway round-robins clients across ready agents.

Request flow: client → gateway `POST /query` → agent `POST /route` → classify →
select worker → worker engine `POST /v1/chat/completions` → answer.

## Layout (domain-driven design)

```
src/t3/
  gossip/           bounded context: SWIM membership and failure detection
  routing/          bounded context: choose the worker for a query
  checkpointing/    bounded context: KV-cache save/restore via llama.cpp slots
  agent/            sidecar process, the composition root
    app.py          create_app(config): mounts routers per enabled capability
    config.py       AgentConfig from env, incl. capability flags
    state.py        AgentState: local worker + gossiped fleet
    http/           one APIRouter per capability, plus shared deps
  gateway/          separate gateway service
dev/                fake_engine.py: stdlib stand-in for llama-server
tests/              pytest
Dockerfile          t3-agent image (gossip-only; --build-arg EXTRAS="--extra routing" for routing)
compose/
  dev.compose.yml   3 agents + 3 fake engines, gossip only
  prod.compose.yml  production deployment (empty for now)
```

Where future work goes:

- Semantic and hybrid routing: `routing/domain/semantic.py` and a hybrid policy
  beside `heuristic.py` (heuristics filter, semantics rank). Embedding models or
  vector lookups go in `routing/infrastructure/`.
- Shipping checkpoints to a shared KV store: a new `CheckpointStore` adapter in
  `checkpointing/infrastructure/` (the port is `checkpointing/domain/store.py`;
  `InMemoryCheckpointStore` is the placeholder). Periodic checkpointing is an
  application-layer loop started from `agent/app.py`.
- Anything other agents must know about (e.g. which prefixes a node has cached)
  travels in the gossiped worker dict.

Each bounded context has three layers:

- `domain/`: pure rules. No I/O, no `requests`, no FastAPI, no torch. Must be
  testable with plain data. Examples: `routing/domain/heuristic.py`,
  `gossip/domain/membership.py`.
- `application/`: use cases that orchestrate domain rules and infrastructure.
  Accept collaborators as parameters where practical (see `route_request`'s
  `classify` and `send` arguments) so they can be stubbed in tests.
- `infrastructure/`: adapters to the outside world (HTTP clients, the Hugging
  Face classifier, llama.cpp metrics scraping). Wrap third-party exceptions in
  the context's own error types (`WorkerRequestError`, `SwimError`,
  `SlotRequestError`).

Dependency rules:

- Dependencies point inward: infrastructure → application → domain. The domain
  never imports from application or infrastructure.
- Bounded contexts do not import each other. `agent/` is where they are wired
  together. `Gossip` talks to `AgentState` only through duck typing (`config`,
  `local_worker()`, `replace_gossip_workers()`, `stop`).
- FastAPI lives only in `agent/http/` and `gateway/`, never in a context.
- Heavy optional imports (torch, transformers) happen only when the capability
  is enabled, so a gossip-only agent installs and starts without them.
- `gateway` is independent and does not import the other packages.
- Add a new bounded context as a new top-level package under `src/t3/` with the
  same three layers.

## Commands

Uses [uv](https://docs.astral.sh/uv/). Do not add `requirements.txt` files;
declare dependencies in `pyproject.toml` and run `uv lock`.

```sh
uv sync                    # core + dev group (gateway, gossip-only agent, tests)
uv sync --extra routing    # also torch + transformers for routing agents
uv run pytest -q           # tests
uv run t3-agent            # agent; config from env, AGENT_PORT default 9000
uv run uvicorn t3.gateway.main:app --port 7000
uv add <pkg>               # runtime dependency
uv add --optional routing <pkg>   # routing-only dependency
uv add --dev <pkg>         # dev tool
```

Agent image:

```sh
docker build -t t3-agent:latest .                                  # gossip-only
docker build -t t3-agent:routing --build-arg EXTRAS="--extra routing" .
```

Gossip cluster test (podman or docker):

```sh
alias dc='docker compose -f compose/dev.compose.yml'
dc up --build -d
curl -s localhost:19001/swim/members
dc stop agent-3    # suspect within ~1s, dead after SUSPECT_TIMEOUT
dc start agent-3   # rejoins with a higher incarnation
dc down
```

With rootless podman, `docker run -p` on the default (pasta) network may
reset connections to published ports; use `--network bridge`. Compose
already uses a bridge network.

Python 3.14+ (`.python-version` pins 3.14).

## Conventions and gotchas

- Workers are plain dicts:
  `{id, model_type, url, healthy, processing, deferred, observed_at}`. This is
  also the wire format between nodes, validated by `WorkerMetadata` in
  `agent/http/gossip.py`. Keep those in sync when you change the shape.
- `model_type` is `"small"` or `"large"`; the label mapping lives in
  `routing/domain/complexity.py`.
- The classifier loads lazily. Importing `t3` must not require torch, so keep
  `torch`/`transformers` imports inside functions.
- Gossip statuses are the strings `alive`, `suspect`, `dead`. Membership merge
  rules: a higher incarnation wins outright; for the same incarnation, the
  newest version wins for metrics and the worst status wins for liveness. A node
  that hears it is suspected refutes by bumping its own incarnation.
- Shared state is guarded by `threading.Lock`. Never hold a lock across an HTTP
  call.
- There is no authentication between gateway, agents and engines yet. Run
  them only on a private network. When adding auth, add one FastAPI dependency
  in `agent/http/deps.py` and send the header from `SwimClient` and the
  gateway's `proxy_client.py`.
- Worker URLs from gossip must be in `ALLOWED_ENGINE_URLS`. Do not relax this
  check; it stops a peer from redirecting queries to arbitrary hosts.
- `PEER_ROUTER_URLS` can be the same list for every agent; `ADVERTISE_URL`
  (the agent's own router URL) is filtered out so it never pings itself.
- Checkpointing needs llama-server started with `--slot-save-path DIR`.
- Configuration comes only from environment variables (`agent/config.py`,
  `gateway/gateway_config.py`). Never commit secrets or `.env` files.
- The gateway never retries a dispatched `POST /route`, because inference may
  already be running.
