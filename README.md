# t3
Talk of the Token

Peer-to-peer LLM serving. Each node runs a llama.cpp engine with the T3 agent
beside it. The agent **gossips** cluster state, **routes** queries, and
**checkpoints** the KV cache. Code layout and conventions: [AGENTS.md](AGENTS.md).

## Dev setup

Needs [uv](https://docs.astral.sh/uv/) and Docker or Podman.

```sh
uv sync            # Python 3.14 venv + deps
uv run pytest -q   # tests
```

Add `--extra routing` to `uv sync` if you need the routing classifier (torch).

## Entrypoints

| Command | What it runs |
|---|---|
| `uv run agent` | T3 agent on `:9000` (`AGENT_PORT`) |
| `uv run gossip` | agent with gossip only, no routing or checkpointing |
| `uv run gateway` | round-robin gateway on `:7000` (`GATEWAY_PORT`) |
| `uv run fake-engine --port 8000` | stand-in llama.cpp server |

Servers are configured with environment variables, see
`src/t3/agent/config.py`. `LOG_LEVEL=DEBUG` shows every ping.

## Run nodes locally

Each node is a fake engine plus a gossip agent. `dev/env/` has the config for
3 nodes. Run each line in its own terminal:

```sh
uv run fake-engine --port 8201
uv run fake-engine --port 8202
uv run fake-engine --port 8203

uv run --env-file dev/env/node-1.env gossip
uv run --env-file dev/env/node-2.env gossip
uv run --env-file dev/env/node-3.env gossip
```

Check a node's view: `curl -s localhost:9201/swim/members`

## Docker cluster

3 nodes (agent + fake engine each) and a debug `bastion`.

Start it:

```sh
docker compose -f compose/dev.compose.yml up --build -d
```

Watch gossip (in another terminal):

```sh
docker compose -f compose/dev.compose.yml logs -f
```

See each node's view of the cluster:

```sh
docker compose -f compose/dev.compose.yml exec bastion t3-cluster
```

Simulate a failure, then stop everything:

```sh
docker compose -f compose/dev.compose.yml stop node-3
docker compose -f compose/dev.compose.yml down
```
