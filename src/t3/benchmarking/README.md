# bench

Black-box benchmarks of a running T3 cluster. Design: `docs/benchmarking-proposal.md`.

```mermaid
flowchart LR
  bench(["bench<br/>E1–E6"])

  subgraph T3["T3 cluster"]
    direction LR
    gw["gateway"] --> agents["agents<br/>SWIM gossip"] --> engines["llama-server"]
  end

  subgraph OBS["Observability"]
    direction TB
    prom[("Prometheus")] --> graf["Grafana<br/>Mission Control"]
    nodeexp["node-exporter<br/>GPU · host"] --> prom
    cadv["cAdvisor<br/>containers"] --> prom
  end

  bench -->|"queries · E2 E3 E5"| gw
  bench -->|"direct · E1 E2 E6"| engines
  bench -.->|"poll /swim/members · 100 ms"| agents
  bench ==>|"kill / start · E4 E5"| T3

  bench -.->|"live /metrics"| prom
  engines -.->|"/metrics"| prom

  bench --> results[("results/run-id/")]
  prom -->|"run-window export"| results
```

Solid: requests · dotted: metrics and polling · thick: fault injection.

## Run

```sh
uv sync --extra bench && cp bench.example.toml bench.toml   # set gateway, nodes, containers
docker compose -f compose/observability.compose.yml up -d   # after the cluster; T3_NETWORK=<project>_default if not t3-inference

uv run bench workload pool --hf-dataset tatsu-lab/alpaca --count-tokens
uv run bench workload fixed --lengths 256 1024 2048 4096 8192 --count 20

uv run bench e4 --iterations 1 --victims node-3     # 1-min smoke test of the whole path
uv run bench e1 --lengths 256 1024 4096 --concurrency 1 2 4 8
uv run bench e2 --pairs 50
uv run bench e3 --rates 0.25 0.5 1 2 4 --tag t3
uv run bench e3 --rates 0.25 0.5 1 2 4 --target rr --tag rr
uv run bench e4 --iterations 20
uv run bench e5 --rate 1 --victim node-2 --kill-at 60 --restart-at 150 --duration 300
uv run bench e6 --per-length 5 --repeat 3

uv run bench report results/2026*-e* --out results/report    # report.md + PNGs
```

| | Measures | Notes |
|---|---|---|
| E1 | engine TTFT, TPOT, tok/s vs concurrency × prompt length | direct to engine, streaming |
| E2 | per-request T3 overhead | same prompt via gateway, then direct to the same engine; slots erased |
| E3 | latency, goodput, errors vs offered load | open-loop Poisson; `--target rr` is the baseline. Pick rates from E1 |
| E4 | time to suspect / dead / rejoin, per observer | `--wait-routable` adds engine-healthy time |
| E5 | errors and recovery time when a node dies under load | no `--restart-at` leaves the node down |
| E6 | KV restore vs recompute, break-even bandwidth | kvbench's method; needs checkpointing on |

Use llama-server `--temp 0` so E2's answers match on both paths. Ctrl-C keeps what's recorded so far.

## Output: `results/<UTC>-<exp>[-tag]/`

| File | Contents |
|---|---|
| `manifest.json` | params, cluster, git SHA, times, status |
| `requests.jsonl` | one line per request; **reported numbers come from here** |
| `events.jsonl` | steps, kills, restarts |
| `membership.jsonl` | each agent's view of each node, on change (100 ms poll) |
| `metrics.jsonl` | Prometheus: engines, GPU, containers |
| `summary.json` | the experiment's numbers |

## Live metrics (contract with `observability/grafana/dashboards/mission-control.json`)

`t3_bench_` + `requests_total`, `request_latency_seconds`, `ttft_seconds`, `output_tokens_total`,
`inflight`, `offered_rate`, `concurrency`, `run_active`, `events_total{kind,node}`,
`member_status{observer,member}` (0 alive · 1 suspect · 2 dead · 3 unreachable), `routed_total{worker}`.

Troubleshooting: Prometheus targets at `:9090/targets`; engine list in
`observability/prometheus/targets/engines.yml`; no GPU panels means node-exporter has no `node_drm_*` metrics.
