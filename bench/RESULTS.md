# Results (first pass, December 2026)

> **Superseded.** Run `uv run bench/simulate.py` for the current report
> (`bench/results/report.md`). It uses the GSM8K workload, measured router
> error rates and the routing code on main. The numbers below came from an
> earlier synthetic workload, before main's random tie-breaking. The
> throughput (`req/s`) columns there counted offered load, not completions.

The gossip numbers are **measured** on the real agent code (localhost, fake
engines). Everything else comes from the **simulators**, using default engine
speeds: a 1B-class small model at 10 ms per decode step, an 8B-class large model
at 30 ms, 4 slots each, prefill at 6000 and 2000 tok/s. Rerun with
`--engine-profile` from `calibrate_engine.py` before quoting any of it. Answer
accuracy, router accuracy and router overhead are out of scope. In their place,
"hard→small %" counts requests that need the large model but were served by
the small one, a stand-in for lost quality.

## Measured: gossip (`measure_gossip.py`, default config)

| | 3 nodes, kill | 3 nodes, hang | 6 nodes, kill |
|---|---|---|---|
| Load signal age p50 / p99 | 1.14 / 2.09 s | 1.19 / 2.03 s | 1.17 / 2.21 s |
| First survivor marks SUSPECT, p50 / p99 | 0.71 / 0.84 s | 1.44 / 1.98 s | 0.14 / 0.99 s |
| All survivors mark DEAD, p50 / p99 | 3.96 / 4.03 s | 5.56 / 6.06 s | 4.02 / 4.04 s |

The routing snapshot is republished once per gossip round. An agent therefore
routes on load that is about 1 to 3 s old, and it stops using a failed node
within about 1 to 2 s.

## RQ1: complexity and load together vs either alone

Topology small:2,large:4. Load is relative to ideal capacity (2.74 req/s).
Latency is in seconds. Seed 1; the orderings below held across seeds 1 to 4.

| load | policy | TTFT p50 | TTFT p99 | E2E p50 | E2E p99 | large % | hard→small % |
|---|---|---|---|---|---|---|---|
| 0.6 | round_robin | 0.02 | 16.1 | 6.01 | 59.3 | 67 | 33 |
| 0.6 | load_only | 0.01 | 4.3 | 3.52 | 42.2 | 45 | 57 |
| 0.6 | complexity_only | 0.01 | 31.1 | 2.02 | 72.3 | 22 | 0 |
| 0.6 | **hybrid** | 0.01 | 1.1 | 2.01 | 61.5 | 22 | 0 |
| 0.9 | round_robin | 26.8 | 134.5 | 37.33 | 150.6 | 67 | 33 |
| 0.9 | load_only | 0.02 | 12.6 | 4.61 | 54.3 | 45 | 52 |
| 0.9 | complexity_only | 0.01 | 111.5 | 2.21 | 140.4 | 23 | 0 |
| 0.9 | **hybrid** | 0.01 | 26.1 | 2.26 | 82.4 | 23 | 0 |

**Answer: yes against complexity-only and round-robin. Against load-only it is
a trade-off.**

- Against complexity-only, hybrid has the same quality, the same median and the
  same large-model share. Its TTFT P99 was lower in all 8 runs (4 seeds x 2
  loads), by 1.3 to 28 times, about 2.5 times at the median. Load awareness
  pays off in the tail, inside a tier.
- Against load-only, hybrid has a much better median E2E (2.0 to 2.5 s vs 3.5 to
  5.1 s), because easy queries stay on fast small engines. Load-only usually has
  the better tail at high load, but only because it sends 49 to 58% of hard
  queries to small models. With accuracy excluded, load-only looks good on tail
  latency; with accuracy, it would not.
- Round-robin is worst on every count.
- Staleness costs tail latency. With instant load information (`--fresh-load`),
  hybrid's TTFT P99 at 0.6 drops from 1.1 to 0.28 s. Polling every 0.5 s instead
  of 2 s brings it to 0.38 s. Across seeds the stale P99 ranged from 1.1 to
  17.7 s, and these bursts are what fresher load removes. All agents read the
  same stale minimum and tie-break the same way (`min` takes the first worker),
  so they pile onto one engine until the next poll. At 0.9 load the large tier
  is simply full, so fresher information helps less (26 to 22 s).

### Defect found: an agent never routes to its own engine

`select_worker` skips `proxy_id`. In the dev compose shape (small:2,large:1),
the large node's agent has no large peer. Every hard query that the gateway
sends it gets a 503. In the simulation, **7 to 8% of all requests fail** with
hybrid or complexity-only, and none fail with `--include-self`. The gateway's
`/ready` check does not catch this, because the node still has small peers.

## RQ2: learned classifier vs heuristic (`sim_classifier.py`)

Measured latency: the keyword-and-length heuristic in `sim_classifier.py`
takes 1.3 µs per query (p99 2.2 µs). The learned classifier
(`cnuland/llm-d-sc-complexity-v2`) was not timed here because torch is not
installed. Run `uv sync --extra routing` and pass `--measure-learned`. Neither
classifier's accuracy is measured, so error rates are swept. "Error" is the
share of queries sent to the wrong model tier. Hybrid policy, small:2,large:4,
mean of 3 seeds.

Median E2E in seconds (oracle: 2.09 at 0.6 load, 2.35 at 0.9):

| classifier | 0.6 load | 0.9 load | large % | hard→small % |
|---|---|---|---|---|
| heuristic, 15% error | 2.50 | 2.97 | 32 | 13 |
| heuristic, 25% error | 2.88 | 4.02 | 39 | 21 |
| heuristic, 35% error | 3.20 | 5.35 | 43 | 32 |
| learned, 5% error, 30 ms | 2.24 | 2.53 | 28 | 4 |
| learned, 10% error, 30 ms | 2.37 | 2.73 | 30 | 8 |
| learned, 10% error, 300 ms | 2.65 | 3.05 | 30 | 8 |
| learned, 15% error, 30 ms | 2.52 | 3.01 | 33 | 13 |

Break-even: the slowest the learned classifier can be and still beat the
heuristic on median E2E, in ms:

| load | learned error | vs heuristic 15% | vs heuristic 25% | vs heuristic 35% |
|---|---|---|---|---|
| 0.6 | 5% | 297 | 625 | 1000 |
| 0.6 | 10% | 141 | 547 | 875 |
| 0.6 | 15% | about 0 | 406 | 719 |
| 0.9 | 5% | 484 | 1438 | >2000 |
| 0.9 | 10% | 227 | 1250 | 1938 |
| 0.9 | 15% | about 0 | 1031 | 1875 |

**Answer: yes, unless the heuristic is nearly as accurate. The learned
classifier can afford about 35 ms per point of error it saves at moderate
load, and about 85 to 130 ms per point near saturation.**

- Classifier latency adds about one for one to TTFT and E2E (10 ms to 300 ms
  raises median E2E by 0.28 s). Each agent sees under 0.5 req/s, so the
  per-agent FIFO stays nearly empty even at 300 ms.
- Each point of misrouting costs about 35 ms of median E2E at 0.6 load and 105
  to 130 ms at 0.9. An easy query sent to the large tier decodes 3 times slower
  and takes capacity from hard queries, which matters more as that tier fills.
- So the break-even latency is roughly (heuristic error − learned error) ×
  35 ms at moderate load. A typical CPU text classifier (tens of ms) pays for
  itself if it misroutes 1 or 2 points less than the heuristic. If the two are
  equally accurate, the heuristic wins, because it is about 20,000 times faster.
- The tail latencies (P99) of the classifiers differ by less than the noise
  between seeds. RQ2 is decided at the median.
- What decides RQ2 is the gap in accuracy between the two classifiers, which
  this pass does not measure. With a labeled query set, measure both error
  rates and read the matching cell above. (Equal error rates give about 0 ms;
  the 0.6-load run showed 16 ms, which is timing noise.)

## RQ3: hot switching vs restart, by crash point

Request: 400 prompt + 800 output tokens, KV checkpoint every 128 tokens,
10 GbE to the KV store.

**Engine crash** (its agent survives and sees the connection reset, about 5 ms),
large model:

| crash at | restart | token log | hot switch | restart / hot switch |
|---|---|---|---|---|
| 10% | 3.1 s | 0.28 s | 0.15 s | 21× |
| 50% | 15.1 s | 0.44 s | 0.21 s | 72× |
| 90% | 27.0 s | 0.60 s | 0.26 s | 104× |

**Hung node** (detected by SWIM SUSPECT, measured p50 1.44 s), large model:

| crash at | restart | token log | hot switch | restart / hot switch |
|---|---|---|---|---|
| 10% | 4.7 s | 1.72 s | 1.59 s | 3× |
| 50% | 16.6 s | 1.88 s | 1.64 s | 10× |
| 90% | 28.4 s | 2.04 s | 1.70 s | 17× |

| | none | restart | token log | hot switch |
|---|---|---|---|---|
| Wasted GPU work, crash at 50% | 400 prefill + 400 decode (15 s) | 400 prefill + 400 decode (15 s) | 800 prefill (0.4 s) | about 64 prefill (0.03 s) |
| Lost / repeated tokens | 400 lost (request fails) | 0 / 400 repeated | 0 / 0 | 0 / 0 |
| No-crash overhead | 0 | 0 | about 0 | 4.9% (every 128 tok), 2.6% (every 256 tok) |

**Answer: hot switching cuts recovery from tens of seconds to well under one
second plus detection. The gap grows linearly with the crash point, because
restart redoes every decoded token while hot switching redoes at most one
checkpoint interval.**

- Restart's recovery grows at the decode rate: about 37 ms per generated token
  on the large model. Hot switching stays nearly flat: KV fetch and restore grow by
  about 0.2 ms per token.
- Detection sets the floor. After a node hangs, the 1.4 s SWIM detection
  dominates both hot switching and the token log, and the two differ by only
  0.1 to 0.3 s. Faster detection matters more than faster restore. One option:
  abort in-flight requests on SUSPECT instead of waiting for the 120 s HTTP
  timeout.
- The token log gets over 95% of the benefit with no checkpointing overhead:
  it is never more than about 0.35 s slower than hot switching. Hot switching
  only clearly wins with long contexts, slow prefill (CPU engines), or the
  large model at late crash points.
- The 5% no-crash budget forces checkpoints every 128 tokens or more, because
  llama-server's slot save stalls every slot on the server. That bound decides
  how much work hot switching can save.
- Repeated tokens under restart are only 0 if decoding is deterministic and the
  gateway drops the duplicates. With sampling, the replayed tokens differ from
  what the client already has.
