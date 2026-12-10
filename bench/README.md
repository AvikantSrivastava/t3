# bench

Scripts that measure T3 and answer the research questions. Run them from the
repo root with `uv run bench/<script>.py`.

**One command for everything:** `uv run bench/simulate.py` (about 2 minutes;
`--quick` takes seconds) writes `bench/results/report.md` with every metric
and a findings section for each research question. It needs both extras:
`uv sync --extra routing --extra bench` (torch for the learned classifier,
`datasets` for GSM8K). They run in the project
environment, so they import `t3` directly. `--help` lists every knob, and
`--json FILE` saves raw results.

| Script | What it measures | Real or modeled |
|---|---|---|
| `simulate.py` | All of the below in one run, and one report (`results/report.md`, `results/report.json`) | Mixed; each section says which |
| `gsm8k.py` | Router error rates on a frozen 100-question GSM8K subset (50 easy, 50 hard by solution steps): accuracy, misrouting, confusion, latency; `--simulate` replays it through the cluster | **Real** classifiers on real data; the cluster is modeled |
| `measure_gossip.py` | Age of the gossiped load signal; SWIM failure detection time (`--mode kill` or `hang`) | **Real**: starts N agents and fake engines on localhost |
| `sim_routing.py` | RQ1: TTFT and E2E (p50, p99), throughput, large-model share, misrouting, per routing policy | Model; the hybrid policy is the agent's own `select_worker` |
| `sim_classifier.py` | RQ2: classifier latency (heuristic measured; learned with `--measure-learned`), then a sweep of latency and error rate with break-even latencies | Latency is real; the cluster is modeled with `sim_routing.py` |
| `sim_recovery.py` | RQ3: recovery time, wasted GPU work, lost/repeated tokens, no-crash overhead, by crash point | Model; detection times come from `measure_gossip.py` |
| `loadtest.py` | E2E (p50, p99), throughput and errors against a running gateway; A/B overhead with `--compare` | **Real**: needs a running deployment |
| `calibrate_engine.py` | Decode/prefill speed, batch slowdown, TTFT, KV slot save/restore cost | **Real**: needs llama-server; writes a profile the simulators read |

## Why simulators

Most of what the research questions compare does not exist yet:

- The agent implements only the hybrid policy. Round-robin, load-only and
  complexity-only are simulated beside it.
- The serving path is not streaming (`stream: False`), so TTFT cannot be
  observed end to end yet.
- Worker hot switching works, but its baselines (restart, token log alone) do
  not exist. Proxy failover is not built: the gateway never retries. An engine
  that hangs without closing its connection is only noticed after 120 s.

`simulate.py` defaults to the homelab: one slot per engine and the speeds in
`homelab.json`, from the engines' own `/metrics` (one request at a time).
Prefill there was measured on short prompts, so it is probably too low. The
single-purpose scripts still default to 4 slots and assumed speeds: pass
`--slots 1 --engine-profile bench/homelab.json`.

The simulators keep the real system's behavior wherever it exists: the
agent's `select_worker`, metrics polled every 2 s and gossiped every 1 s, and
the rule that an agent never routes to its own engine.

## Typical workflow

```sh
# 1. Real gossip numbers (about a minute each)
uv run bench/measure_gossip.py --json kill.json
uv run bench/measure_gossip.py --mode hang --json hang.json

# 2. Real engine numbers, once per model (not on the homelab: engines are private; needs llama-server --parallel 4 --slot-save-path DIR)
uv run bench/calibrate_engine.py --url http://HOST:8080 --model-type small --profile profile.json
uv run bench/calibrate_engine.py --url http://HOST:8080 --model-type large --profile profile.json

# 3. Research questions
uv run bench/sim_routing.py --engine-profile profile.json                  # RQ1
uv run bench/sim_classifier.py --engine-profile profile.json --measure-learned   # RQ2
uv run bench/sim_routing.py --topology small:2,large:1                     # dev compose shape
uv run bench/sim_recovery.py --engine-profile profile.json --gossip-json hang.json   # RQ3

# 4. Live deployment
uv run bench/loadtest.py --url http://GATEWAY:7000 --rate 0.05 --duration 600 --json off.json
uv run bench/loadtest.py --compare off.json on.json
```

The results and answers are in [RESULTS.md](RESULTS.md).
