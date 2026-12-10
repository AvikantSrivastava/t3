# AGENTS.md

Guidance for coding agents working in this repository.

## What this is

T3 ("Talk of the Token") is peer-to-peer LLM serving. Each pod runs a
llama.cpp engine (small or large model) and, beside it in the same pod, the
**T3 agent** (`src/t3/agent`). The agent has three capabilities:

1. **Gossip** (always on): SWIM-style exchange of membership and worker state
   (load, health) with every other agent.
2. **Routing** (`ROUTING_ENABLED`, default on): a complexity classifier picks
   the model size, then gossiped load picks the worker.
3. **KV-cache checkpointing** (`CHECKPOINTING_ENABLED`, default off): save the
   local engine's KV cache through llama.cpp's slot API to a shared blob store,
   and restore it on any node running the same model.

A separate gateway round-robins clients across ready agents.

Request flow: client → gateway `POST /query` → proxy agent `POST /route` →
classify → select worker → worker agent `POST /generate` → its own engine
`POST /completion`, in segments → answer.

## Target design

From the course project proposal (COMPSCI 532, October 2026). This is where the
project is going; "Status" says what exists.

Research questions: does routing on complexity *and* load beat either alone
(RQ1), is a learned complexity router worth its cost over rules (RQ2), and how
much does hot switching save over restarting a request (RQ3)?

### Roles

Every request uses two different nodes, so one crash never loses both the text
the user has seen and the model's progress:

- **Proxy**: classifies the query, picks the worker, relays the answer, and
  holds the request's **token log** (every token generated so far).
- **Worker**: runs the model and holds the **KV cache**.

Any node can take either role, but never both for the same request.

Engines are private: each listens only on localhost inside its node, and the
gateway is the only published port. A proxy therefore talks to the worker's
*agent*, which calls its own engine:

    client → gateway → proxy agent → worker agent → worker's engine

The gateway is a plain load balancer over the proxies. It gives each request an
id and holds the client's connection; if a proxy dies it sends the same id to
another one. It knows nothing about workers and is assumed to stay up.

### Model routing

1. Complexity picks the model size: `SIMPLE`/`MEDIUM` → small,
   `COMPLEX`/`REASONING` → large. Hard queries never go to a small model.
2. Load picks the worker of that size, skipping suspect and dead nodes. Target
   score: `w1 * queue depth + w2 * recent latency + w3 * KV-cache usage`. GPU
   utilization is no use as a signal: every node shares one GPU.
3. A simple query may use a large model that is nearly idle.

### Hot switching

Worker dies:

1. The worker checkpoints its KV cache after every 256-token segment (see
   "Segmented generation").
2. The proxy notices a broken stream, a timeout, or a death in gossip.
3. It picks another worker with the **same model**, since a KV cache only works
   with the model that made it.
4. That worker restores the dead node's checkpoint, recomputes only the tokens
   logged after it, and carries on. No token is lost or repeated.

A stale or missing checkpoint costs time, never correctness: the token log is
the source of truth and the cache only saves recomputing it.

Proxy dies:

1. The worker keeps generating, because its own agent holds the connection to
   the engine and buffers the tokens.
2. The gateway sends the same request id to another proxy.
3. That proxy finds the worker already running the id and attaches to it. The
   KV cache never moves.

Either way the client's connection stays open and its request completes. Losing
the proxy and the worker of one request at the same time is out of scope.

### Segmented generation

llama-server holds a slot save until generation stops, so a crash partway
through a long answer would find no checkpoint of it. The worker's agent
therefore asks its engine for at most 256 tokens at a time, saves the slot
between segments, and continues from the token log (`[prompt, *token_ids]`) until the answer ends. The
slot still holds the cache, so continuing recomputes almost nothing.

Known cost: with one slot, another queued request can run in the gap and evict
our cache. The answer stays correct, but its next segment may have to recompute.

The save blocks the answer, but the upload runs in the background. A segment
that ends while the previous upload is still running skips its checkpoint.

Rejected: saving only between answers. It is simpler, but the new worker would
recompute the whole answer so far.

### Where we differ from the proposal

| | Proposal | Here |
|---|---|---|
| Engine | vLLM | llama.cpp (`llama-server`) |
| Proxies | small-model nodes only | any node |
| Checkpoints | LMCache, every N tokens | slot API + S3 blob store, every 256-token segment |
| Nodes | 4 small, 2 large | 3 small, 3 large |
| Small model | Qwen2.5-1.5B | Gemma 4 E4B |
| Large model | Qwen2.5-7B | Qwen3.6-35B-A3B |
| Learned classifier | zero-shot small LLM | fine-tuned BERT (`cnuland/llm-d-sc-complexity-v2`) |

### What llama-server allows

Measured on our image with Qwen3.5-9B, CPU only, greedy decoding:

- `/completion` accepts `[prompt, *token_ids]`, so an answer can resume from a
  token log. Resumed on a second engine, with or without a restored checkpoint,
  it matched the uninterrupted answer token for token.
- A slot save waits until generation **ends**, so a long answer gets no
  checkpoint while it is being written. A save between two segments took 0.1 s,
  and the next segment recomputed one token.

### Status

| Piece | State |
|---|---|
| Gossip, failure detection | done |
| Periodic checkpoints, restore on another node by request | done |
| Classifier routing, least-queue worker choice | done |
| Routing and gateway in `dev-inference.compose.yml` | built, not run yet |
| Segmented generation, checkpoint between segments (plus the 30 s timer) | done |
| Worker hot switching | done; crash-tested with CPU engines |
| Rule-based complexity router (RQ2 baseline) | not started |
| Latency and KV usage in the load score; idle large model for simple queries | not started |
| Streaming to the client | not started |
| Proxy hot switching | done; crash-tested with fake engines |
| Private engines, agent-to-agent requests | done |
| Request ids | done: the gateway makes one per query |
| Crash injection, experiments, baselines | not started |

### To do later

- **KV-cache cleanup**: nothing deletes old checkpoints yet, neither the blobs
  in the object store nor the slot files on each node. Decide who owns it.
- **Gateway queueing**: the gateway will become the only way in, for load tests
  too, and needs some way to queue requests.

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
  cli.py            entrypoints: agent, gossip, gateway, fake-engine
  devtools/         fake_engine.py (stdlib llama-server stand-in)
dev/                env/ (local node configs), bastion/, node-entrypoint.sh
tests/              pytest
Dockerfile          default target: agent alone; `dev-node` target: agent + fake engine
compose/
  dev.compose.yml   3 nodes, each one container (agent + fake engine)
  prod.compose.yml  production deployment (empty for now)
```

Where future work goes:

- Routing policies: complexity rules and load scoring go in `routing/domain/`
  beside `complexity.py` and `heuristic.py`; classifier models go in
  `routing/infrastructure/`.
- Checkpoint storage: the `BlobStore` port is in `checkpointing/domain/store.py`
  (`S3BlobStore` when `BLOB_STORE_URL` is set, otherwise `InMemoryBlobStore`).
  Any S3 API works: versitygw in dev, S3/R2/GCS in production; credentials come
  from the standard `AWS_*` env vars, and the bucket (`BLOB_STORE_BUCKET`,
  default `kv-cache`) is created on first upload. Each node and slot has one
  blob, `<node>-slot<N>.bin`, overwritten by every checkpoint, so there is no
  index: a restarted node restores its own name and a failover peer restores
  the dead node's. `checkpointing/application/periodic_checkpoints.py` saves
  slot 0 every `CHECKPOINT_INTERVAL_SECONDS` (default 30) and uploads only when
  the slot is non-empty and its file digest changed. Restore at boot is not
  built yet.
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
uv sync --extra s3         # also boto3 for agents with BLOB_STORE_URL
uv run pytest -q           # tests
uv run agent              # agent; config from env, AGENT_PORT default 9000
uv run gossip             # agent with routing + checkpointing off
uv run gateway            # gateway; GATEWAY_PORT default 7000
uv run fake-engine --port 8201                     # llama.cpp stand-in
uv run chatter --hf-dataset tatsu-lab/alpaca --nodes localhost:19001  # load a proxy; --help
uv run chatter --long-context --nodes localhost:19001   # 20 min growing conversation per node
uv run --env-file dev/env/node-1.env gossip        # local node 1 (see dev/env/)
uv add <pkg>               # runtime dependency
uv add --optional routing <pkg>   # routing-only dependency
uv add --dev <pkg>         # dev tool
```

Agent image:

```sh
docker build -t t3-agent:latest .                                  # gossip-only
docker build -t t3-agent:routing --build-arg EXTRAS="--extra routing" .
```

Gossip cluster test (podman or docker). Each node is one container running
the agent on :9000 and a fake engine on :8000, like an agent/engine pod.
`ADVERTISE_URL` must be the agent's reachable name (`http://node-1:9000`), because
it is gossiped to peers, which send the node its work there. `ENGINE_URL` is only
used by the node's own agent:

```sh
docker compose -f compose/dev.compose.yml up --build -d
docker compose -f compose/dev.compose.yml logs -f                    # all nodes (or add node-1)
docker compose -f compose/dev.compose.yml exec bastion t3-cluster    # every node's view
docker compose -f compose/dev.compose.yml exec bastion bash          # shell with curl, jq
docker compose -f compose/dev.compose.yml stop node-3                # suspect ~1s, then dead
docker compose -f compose/dev.compose.yml start node-3               # rejoins, new incarnation
docker compose -f compose/dev.compose.yml down
```

The `bastion` service (`dev/bastion/`) sits on the cluster network; its `NODES`
env lists the nodes `t3-cluster` queries, so update it when adding nodes. The
`blobstore` service (versitygw, S3 API on `:7070`) keeps checkpoints as plain
files in the `blobs` volume; the bastion mounts it read-only at
`/var/lib/t3/blobs`, one directory per bucket.

Checkpoint round trip from the bastion, in the fake-engine stack:

```sh
curl -s node-1:8000/v1/chat/completions -d '{"messages":[{"role":"user","content":"hi"}]}'
curl -s node-1:9000/checkpoints/slots | jq            # engine slot state
curl -s -X POST node-1:9000/checkpoints/slots/0 | jq  # save slot 0, ship blob
ls -lh /var/lib/t3/blobs/kv-cache                     # blobs in the object store
curl -s -X POST node-2:9000/checkpoints/slots/0/restore \
     -H 'content-type: application/json' -d '{"node": "node-1"}'   # {} = own; "slot" picks the source slot
```

In `compose/dev-inference.compose.yml` the engines are private, so `node-1:8000`
is unreachable: send work through a node's agent instead. `kvbench` and
`dev/kv-roundtrip.sh` call engines directly and do not work against that stack.

```sh
curl -s localhost:19001/route -H 'content-type: application/json' \
     -d '{"text": "Prove there are infinitely many primes", "max_tokens": 2000}' | jq
```

Monitoring: `docker compose -f compose/observability.compose.yml up -d prometheus
collector grafana`, after the inference stack; dashboard "T3 Cluster" on `:3000`.
`devtools/collector.py` (stdlib only, run from the source file) exports
membership, engine load, GPU and containers; each agent's `GET /metrics`
(`agent/telemetry.py`) counts requests and hot switches. Their metric names are
used by `observability/grafana/dashboards/t3-cluster.json`.

Each agent logs one `round N | probed ... | view alive= suspect= dead=` line
per round, plus membership events: `X joined`, `Learned of X via Y`
(second-hand gossip), `X is now SUSPECT/DEAD (via Y)`, `X has new incarnation`
(restart), and refutations. `LOG_LEVEL=DEBUG` adds every ping;
`ACCESS_LOG=true` adds uvicorn's per-request lines.

With rootless podman, `docker run -p` on the default (pasta) network may
reset connections to published ports; use `--network bridge`. Compose
already uses a bridge network.

Python 3.14+ (`.python-version` pins 3.14).

## Conventions and gotchas

- Workers are plain dicts:
  `{id, model_type, url, healthy, processing, deferred, engine_metrics,
  observed_at}`, built by `routing/domain/worker.py`. This is also the wire
  format between nodes inside SWIM gossip tables, which are not schema-validated
  yet; readers such as `/cluster/metrics` must tolerate missing keys.
  `engine_metrics` holds every `llamacpp:` metric (prefix stripped, NaN
  dropped); `GET /cluster/metrics` on any agent returns all nodes' copies.
- `model_type` is `"small"` or `"large"`; the label mapping lives in
  `routing/domain/complexity.py`.
- `CLASSIFIER_MODEL` (agent env) picks the Hugging Face complexity classifier;
  default `cnuland/llm-d-sc-complexity-v2`. Its labels must all be keys in
  `routing/domain/complexity.py`, or the agent refuses to start.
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
- A worker's `url` is its agent, never its engine. Worker URLs from gossip must
  be in `PEER_ROUTER_URLS`. Do not relax this check; it stops a peer from
  redirecting queries to arbitrary hosts.
- `PEER_ROUTER_URLS` can be the same list for every agent; `ADVERTISE_URL`
  (the agent's own router URL) is filtered out so it never pings itself.
- Checkpointing needs llama-server started with `--slot-save-path DIR`, and the
  agent must see the same directory as `SLOT_SAVE_PATH` (default
  `/var/lib/t3/slots`): it reads the saved file to ship it and writes fetched
  blobs there before a restore. In Kubernetes that is a shared volume in the
  pod. Blob names come from `blob_name()`, which keeps only `[A-Za-z0-9_-]` of
  the node id, so a request cannot point at another path.
- Configuration comes only from environment variables (`agent/config.py`,
  `gateway/gateway_config.py`). Never commit secrets or `.env` files.
- The gateway retries a `POST /route` on another proxy only when it loses the
  connection or gets a 503. The retry has the same `request_id` and, after a lost
  connection, `resume: true`: the new proxy asks every worker
  `GET /generate/<id>` and attaches to the running answer. A node that is itself
  the worker refuses with 503, so the gateway tries the next.
- `POST /generate` runs in its own thread (`running_answers.py`) and buffers the
  whole answer, so it outlives its proxy. An answer nobody reads stops after
  30 s; a finished one is kept for 60 s.
