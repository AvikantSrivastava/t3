# Benchmarking T3: proposal

**Owner:** Vaibhav · **Status:** draft .

## Goal

Measure the full T3 stack on the homelab with broad coverage: the engines, the
serving path, behaviour under failure, and KV-cache checkpointing.

## System under test

The real homelab deployment:

- gateway → agents → llama-server;
- routing and checkpointing on, with the blob store;
- the observability stack (Prometheus and Grafana), which records every run and
  shows it live.

Every run records its exact configuration in a manifest, so results stay
comparable as the deployment changes.

## Experiments

| ID | Question | Method | Metrics | Figure |
|---|---|---|---|---|
| **E1** Engine baseline | What can one engine deliver on this hardware? | Stream requests straight to each llama-server. Sweep concurrency (1, 2, 4, 8…) × prompt length. | TTFT, time per output token, tokens/s, p50/p95/p99 | latency vs. throughput curve per prompt length |
| **E2** T3 overhead | What does the T3 path add per request? | The same prompts at low load, sent directly to an engine and through the gateway. | end-to-end latency difference, p50/p95 | paired latency distributions |
| **E3** Serving under load | How does T3 behave as offered load rises? | Open-loop Poisson arrivals through the gateway, stepping the rate past saturation. Baseline: client-side round robin straight to the engines. | throughput, latency percentiles, goodput at a latency target, errors, requests per node | latency and goodput vs. offered load, T3 vs. baseline |
| **E4** Failure detection | How fast does the cluster notice a dead node and take it back? | Kill one node's container, then restart it, about 20 times. Poll every agent's `/swim/members` every 100 ms. | time to suspect, time to dead (per observer), time to rejoin | detection-time distributions |
| **E5** Failure under load | What does a node failure cost live traffic? | Run E3 at a fixed moderate rate and kill a node mid-run. | failed requests, length of the error window, time back to steady latency | latency and error timeline with the kill marked |
| **E6** Checkpoint restore vs. recompute | When is restoring a KV cache faster than prefilling again? | For each prompt length: cold prompt on node A, checkpoint, restore on node B, warm prompt on node B. kvbench's method, repeated 3×. | cold vs. warm prefill time, save / upload / download / restore time, blob size, break-even bandwidth | speedup and blob size vs. prompt length |

## Workload

**One source of real prompts for every experiment.** Use a public chat
dataset: ShareGPT, or LMSYS-Chat-1M / WildChat if their terms are acceptable.
The prompt pool is frozen once (ids, text, token counts) and reused everywhere,
so experiments share the same inputs.

**Fixed lengths come from real prompts.** Wherever an experiment needs a fixed
prompt length (E1, E6):

1. Take prompts at least that long.
2. Tokenize them with the served model's own tokenizer (llama-server
   `/tokenize`).
3. Cut each to exactly N tokens and decode it back (`/detokenize`).

This gives realistic text at exact lengths, with no synthetic prompts. Lengths:
256, 1K, 2K, 4K, 8K tokens. Chat prompts thin out at the long end, so prompts
for 4K and 8K may need a long-document source added to the same pool.

**Output length is fixed per run** (`max_tokens`), so prefill and decode can be
compared across runs. Where the engine supports it, generation runs to that
length rather than stopping early.

**Arrival process:** open-loop Poisson at a fixed rate per step. The load
generator does not wait for responses before sending the next request. This
avoids underestimating tail latency, which is what a closed loop (send the next
request only after the last one finishes) does.

## Measurement

- **Client-side, per request:** send, first token and last token timestamps,
  token counts, status, and which node served it. Recorded for every request.
- **Engine-side:** llama.cpp's `timings` block (prompt and generation ms, cached
  tokens) on direct calls, and the engine `/metrics` scraped during runs.
- **Hardware:** GPU (busy, VRAM, power, temperature), host CPU and memory, and
  per-container CPU and memory, pulled from Prometheus for each run's window.
- **Membership:** for E4 and E5 the harness polls every agent's
  `/swim/members` every 100 ms and logs each status change.
- **Hygiene:**
  - a warm-up before measuring;
  - 3 repetitions per configuration, reporting median and spread;
  - fixed seeds, and the same prompt order across compared configurations;
  - clocks synced (NTP) if more than one machine is involved.

## Live view

The harness serves its own `/metrics` while it runs: requests by outcome,
latency and TTFT histograms, in-flight requests, offered rate, answers per
worker, each agent's view of each node, and the kill and restart events.
Prometheus scrapes it along with the engines, node-exporter (host and AMD GPU)
and cAdvisor (containers). The Grafana dashboard "T3 Mission Control" shows it all on one
page, with each run and each kill or restart marked.

The live view is for watching and the demo. Reported numbers come from the
per-request log.

## Output

```
results/<run-id>/
  manifest.json     git SHA, compose file, llama-server flags, models, node list, hardware, times
  requests.jsonl    one line per request
  metrics.jsonl     engine and hardware samples for the run window
  events.jsonl      run start and end, steps, kills, restarts
  membership.jsonl  each agent's view of each node, on every change (E4, E5)
  summary.json      the experiment's numbers
```

One report command turns a set of runs into the figures and a summary table.

## Module

`src/t3/benchmarking/`, run as `uv run bench <experiment>`.

```
benchmarking/
  config.py       the cluster under test (bench.toml)
  workload.py     build and freeze the prompt pool; truncate to N tokens via the engine
  clients.py      gateway and engine requests, one record each
  loadgen.py      open-loop and fixed-concurrency load
  faults.py       kill and restart containers
  collect.py      membership poller; Prometheus export for the run window
  live.py         the harness's /metrics for the live dashboard
  results.py      run directory, manifest, JSONL logs
  analysis.py     percentiles, goodput, detection and recovery times
  experiments/    e1_engine.py … e6_checkpoint.py, one file each
  report.py       figures and tables from results/
```

The observability stack is `compose/observability.compose.yml` with its config
in `observability/`.

The harness only talks to the system from the outside: HTTP to the gateway,
agents and engines, and the container CLI for fault injection. It changes
nothing in `gossip/`, `routing/`, `checkpointing/`, `agent/` or `gateway/`. E6
imports kvbench's `run_once` and `analyze` unchanged. Dependencies (plotting, dataset loading) go in a `bench` optional
extra.

It runs on the homelab host, or on a machine that can reach all the ports and
the container CLI.

## Plan for the day

| Block | Work |
|---|---|
| Morning | Freeze the prompt pool. Smoke-test each experiment at tiny scale. Run E1. |
| Midday | E2, E3 |
| Afternoon | E4, E5, E6 |
| End of day | Generate figures; re-run anything noisy |

## Needed from the homelab

- Machines, GPU model, and VRAM.
- Docker or Podman.
- Which models serve small and large, and how many nodes of each.
- The llama-server flags per node, especially `-np`. These feed the manifest
  and E1's sweep range.
