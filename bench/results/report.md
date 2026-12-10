# T3 simulation report

Generated 2026-12-10 02:28 UTC by `uv run bench/simulate.py` in 104 s.

## Setup

- **Workload:** 100 GSM8K test questions (50 easy with ≤ 2 solution steps → small model; 50 hard with ≥ 5 steps → large model), frozen in `gsm8k_subset.jsonl`. Prompt tokens ≈ 1.3 × words; answer tokens = GSM8K solution tokens × 2.0.
- **Cluster (simulated):** small:3,large:3, 1 slots per engine; small model 14.9 ms/step and 273 prefill tok/s, large 12.6 ms/step and 381 tok/s (measured profile). Ideal capacity 2.52 req/s; loads are fractions of it.
- **Simulation:** 600 s per run, mean of 3 seed(s) per cell. Real agent code decides hybrid routing (`select_worker`); load is gossiped as in the agent (metrics every 2 s, gossip every 1 s, never routing to its own engine).

## 1. Router error on GSM8K (router accuracy and overhead)

| classifier | n   | tier accuracy % | error % | hard→small % | easy→large % | sent to large % | latency p50 ms | latency p99 ms |
|------------|-----|-----------------|---------|--------------|--------------|-----------------|----------------|----------------|
|  heuristic | 100 |           59.00 |   41.00 |        72.00 |        10.00 |           19.00 |           0.01 |           0.03 |
|    learned | 100 |           51.00 |   49.00 |         0.00 |        98.00 |           99.00 |           3.74 |           8.17 |

| classifier | easy → small | easy → large | hard → small | hard → large | labels                             |
|------------|--------------|--------------|--------------|--------------|------------------------------------|
|  heuristic |           45 |            5 |           36 |           14 | COMPLEX: 19, MEDIUM: 78, SIMPLE: 3 |
|    learned |            1 |           49 |            0 |           50 |           REASONING: 99, SIMPLE: 1 |

## 2. Gossip, measured on real agents

**kill** (SIGKILL: refused connections), 3 nodes, 5 trials

| metric              | p50  | p99  |
|---------------------|------|------|
| load signal age (s) | 1.11 | 2.03 |
|   suspect_first (s) | 0.44 | 0.77 |
|     suspect_all (s) | 0.78 | 1.01 |
|      dead_first (s) | 3.45 | 3.78 |
|        dead_all (s) | 3.95 | 4.03 |

**hang** (SIGSTOP: timeouts), 3 nodes, 5 trials

| metric              | p50  | p99  |
|---------------------|------|------|
| load signal age (s) | 1.11 | 2.02 |
|   suspect_first (s) | 1.93 | 1.98 |
|     suspect_all (s) | 1.96 | 2.00 |
|      dead_first (s) | 5.95 | 6.00 |
|        dead_all (s) | 5.97 | 6.02 |

## 3. RQ1: complexity and gossiped load together vs either alone

`labels`: *correct* uses each question's true difficulty, isolating the routing signals; *learned* uses the learned classifier's actual labels.

| load | policy          | labels  | TTFT p50 s | TTFT p99 s | E2E p50 s | E2E p99 s | req/s | tok/s  | fail % | to large % | hard→small % | easy→large % |
|------|-----------------|---------|------------|------------|-----------|-----------|-------|--------|--------|------------|--------------|--------------|
| 0.50 |     round_robin |       - |       1.48 |       9.20 |      3.51 |     11.18 |  1.32 | 170.00 |   0.00 |      49.88 |        49.01 |        48.90 |
| 0.50 |       load_only |       - |       0.44 |       9.34 |      2.65 |     11.56 |  1.32 | 169.82 |   0.00 |      56.71 |        43.40 |        56.78 |
| 0.50 | complexity_only | correct |       0.28 |       7.77 |      2.15 |     10.28 |  1.32 | 169.77 |   0.00 |      47.19 |         0.00 |         0.00 |
| 0.50 | complexity_only | learned |       2.27 |      12.43 |      3.99 |     14.16 |  1.31 | 169.04 |   0.00 |      99.50 |         0.00 |        99.05 |
| 0.50 |          hybrid | correct |       0.23 |       6.05 |      2.03 |      8.57 |  1.32 | 170.09 |   0.00 |      47.19 |         0.00 |         0.00 |
| 0.50 |          hybrid | learned |       1.76 |      10.97 |      3.56 |     12.85 |  1.31 | 169.36 |   0.00 |      99.50 |         0.00 |        99.05 |
| 0.80 |     round_robin |       - |       2.39 |      11.48 |      4.25 |     14.07 |  2.06 | 270.62 |   0.00 |      50.15 |        49.76 |        50.00 |
| 0.80 |       load_only |       - |       1.51 |      12.79 |      3.57 |     14.57 |  2.07 | 270.77 |   0.00 |      54.90 |        45.15 |        54.94 |
| 0.80 | complexity_only | correct |       1.25 |      23.43 |      2.81 |     26.45 |  2.05 | 268.79 |   0.00 |      48.45 |         0.00 |         0.00 |
| 0.80 | complexity_only | learned |      81.85 |     155.04 |     83.34 |    156.41 |  1.69 | 219.53 |   0.00 |      99.22 |         0.00 |        98.49 |
| 0.80 |          hybrid | correct |       1.01 |      13.69 |      2.73 |     16.30 |  2.06 | 270.30 |   0.00 |      48.45 |         0.00 |         0.00 |
| 0.80 |          hybrid | learned |      81.35 |     149.98 |     83.17 |    151.99 |  1.68 | 219.09 |   0.00 |      99.22 |         0.00 |        98.49 |

**Findings**

- **Load 0.5:** hybrid vs complexity-only: TTFT P99 6.05 s vs 7.77 s, E2E P99 8.57 vs 10.28 s, throughput 1.32 vs 1.32 req/s. Hybrid vs load-only: E2E p50 2.03 vs 2.65 s; load-only sends 43% of hard questions to the small model. Round-robin: E2E p50 3.51 s, hard→small 49%.
- **Load 0.8:** hybrid vs complexity-only: TTFT P99 13.69 s vs 23.43 s, E2E P99 16.30 vs 26.45 s, throughput 2.06 vs 2.05 req/s. Hybrid vs load-only: E2E p50 2.73 vs 3.57 s; load-only sends 45% of hard questions to the small model. Round-robin: E2E p50 4.25 s, hard→small 50%.
- Hybrid has the lower TTFT P99 than complexity-only at 2 of 2 loads, at the same large-model share and with no hard questions on the small model. Load-only and round-robin trade quality for latency; only answer accuracy, which this report does not measure, can price that trade.

## 4. RQ2: learned classifier vs heuristic

Hybrid policy. Each question is routed by that classifier's real label, and the classifier's measured latency is added before routing.

| load | classifier | TTFT p50 s | TTFT p99 s | E2E p50 s | E2E p99 s | req/s | tok/s  | fail % | to large % | hard→small % | easy→large % |
|------|------------|------------|------------|-----------|-----------|-------|--------|--------|------------|--------------|--------------|
| 0.50 |     oracle |       0.23 |       6.05 |      2.03 |      8.57 |  1.32 | 170.09 |   0.00 |      47.19 |         0.00 |         0.00 |
| 0.50 |  heuristic |       0.37 |       9.56 |      2.84 |     11.48 |  1.32 | 169.97 |   0.00 |      18.98 |        71.87 |        10.81 |
| 0.50 |    learned |       1.76 |      10.97 |      3.56 |     12.85 |  1.31 | 169.36 |   0.00 |      99.50 |         0.00 |        99.05 |
| 0.80 |     oracle |       1.01 |      13.69 |      2.73 |     16.30 |  2.06 | 270.30 |   0.00 |      48.45 |         0.00 |         0.00 |
| 0.80 |  heuristic |      24.01 |      54.13 |     25.74 |     56.17 |  1.95 | 257.00 |   0.00 |      18.64 |        72.16 |         9.99 |
| 0.80 |    learned |      81.35 |     149.98 |     83.17 |    151.99 |  1.68 | 219.09 |   0.00 |      99.22 |         0.00 |        98.49 |

**Findings**

- **heuristic:** tier accuracy 59%, sends 72% of hard questions to the small model and 10% of easy ones to the large model; 0.01 ms per question (p99 0.03 ms).
- **learned:** tier accuracy 51%, sends 0% of hard questions to the small model and 98% of easy ones to the large model; 3.74 ms per question (p99 8.17 ms).
- **Load 0.5:** E2E p50 oracle 2.03 s, learned 3.56 s, heuristic 2.84 s; TTFT P99 6.05 / 10.97 / 9.56 s. Classifier latency is 0.11% of the learned arm's median E2E. With its current labels the learned classifier loses to the heuristic on median E2E even at zero latency.
- **Load 0.8:** E2E p50 oracle 2.73 s, learned 83.17 s, heuristic 25.74 s; TTFT P99 13.69 / 149.98 / 54.13 s. Classifier latency is 0.00% of the learned arm's median E2E. With its current labels the learned classifier loses to the heuristic on median E2E even at zero latency.
- On this subset the classifier's latency is negligible; its labels decide the outcome. A classifier that labels nearly everything one way turns hybrid routing into single-tier routing.

## 5a. RQ3: GSM8K hard question (66 prompt + 189 answer tokens, large model)

Recovery time from failure to the next new token. *crash*: engine process dies, the stream resets (~5 ms). *hang*: worker stops responding; T3 notices at its 120 s read timeout. *hang_suspect*: if the proxy aborted when gossip marks the worker SUSPECT (measured in §2). *none* fails the request: every token not yet produced is lost.

| crash at | strategy   | crash p50 s | crash p99 s | hang p50 s | hang p99 s | hang_suspect p50 s | hang_suspect p99 s | prefill redone | decode redone | wasted GPU s | lost tok | repeated tok |
|----------|------------|-------------|-------------|------------|------------|--------------------|--------------------|----------------|---------------|--------------|----------|--------------|
|      10% |       none |      failed |      failed |     failed |     failed |             failed |             failed |             66 |            16 |         0.37 |      173 |            0 |
|      10% |    restart |        0.35 |        1.99 |     120.35 |     121.99 |               2.18 |               3.94 |             66 |            13 |         0.34 |        0 |           13 |
|      10% |  token_log |        0.23 |        0.57 |     120.23 |     120.56 |               2.15 |               2.52 |             81 |             0 |         0.21 |        0 |            0 |
|      10% | hot_switch |        0.07 |        0.41 |     120.06 |     120.41 |               1.99 |               2.36 |             12 |             0 |         0.03 |        0 |            0 |
|      25% |       none |      failed |      failed |     failed |     failed |             failed |             failed |             66 |            46 |         0.75 |      143 |            0 |
|      25% |    restart |        0.80 |        2.37 |     120.79 |     122.37 |               2.30 |               4.31 |             66 |            48 |         0.78 |        0 |           48 |
|      25% |  token_log |        0.32 |        0.64 |     120.32 |     120.64 |               2.15 |               2.60 |            116 |             0 |         0.30 |        0 |            0 |
|      25% | hot_switch |        0.15 |        0.49 |     120.14 |     120.48 |               1.99 |               2.44 |             44 |             0 |         0.12 |        0 |            0 |
|      50% |       none |      failed |      failed |     failed |     failed |             failed |             failed |             66 |            95 |         1.37 |       94 |            0 |
|      50% |    restart |        1.39 |        2.56 |     121.38 |     122.55 |               2.96 |               4.53 |             66 |            95 |         1.37 |        0 |           95 |
|      50% |  token_log |        0.44 |        0.68 |     120.43 |     120.68 |               2.17 |               2.66 |            160 |             0 |         0.42 |        0 |            0 |
|      50% | hot_switch |        0.29 |        0.53 |     120.28 |     120.52 |               2.03 |               2.50 |             96 |             0 |         0.25 |        0 |            0 |
|      75% |       none |      failed |      failed |     failed |     failed |             failed |             failed |             66 |           140 |         1.94 |       49 |            0 |
|      75% |    restart |        1.98 |        2.56 |     121.98 |     122.55 |               3.58 |               4.53 |             66 |           142 |         1.96 |        0 |          142 |
|      75% |  token_log |        0.57 |        0.68 |     120.56 |     120.68 |               2.30 |               2.66 |            210 |             0 |         0.55 |        0 |            0 |
|      75% | hot_switch |        0.41 |        0.53 |     120.40 |     120.52 |               2.12 |               2.50 |            142 |             0 |         0.37 |        0 |            0 |
|      90% |       none |      failed |      failed |     failed |     failed |             failed |             failed |             66 |           168 |         2.29 |       21 |            0 |
|      90% |    restart |        2.33 |        2.56 |     122.33 |     122.55 |               3.59 |               4.53 |             66 |           170 |         2.32 |        0 |          170 |
|      90% |  token_log |        0.62 |        0.68 |     120.62 |     120.68 |               2.38 |               2.66 |            231 |             0 |         0.61 |        0 |            0 |
|      90% | hot_switch |        0.45 |        0.53 |     120.45 |     120.52 |               2.19 |               2.50 |            160 |             0 |         0.42 |        0 |            0 |

No-crash overhead of checkpointing:

| model | checkpoint every | hot_switch overhead % | token_log overhead % | final checkpoint MB |
|-------|------------------|-----------------------|----------------------|---------------------|
| large |               64 |                  1.31 |                 0.00 |               33.42 |
| large |              128 |                  0.74 |                 0.00 |               33.42 |
| large |              256 |                  0.00 |                 0.00 |               33.42 |
| large |              512 |                  0.00 |                 0.00 |               33.42 |
| large |             1024 |                  0.00 |                 0.00 |               33.42 |

**Findings**

- **crash** (restart / token log / hot switch, p50): 10%: 0.35 / 0.23 / 0.07 s (5.4×); 25%: 0.80 / 0.32 / 0.15 s (5.3×); 50%: 1.39 / 0.44 / 0.29 s (4.9×); 75%: 1.98 / 0.57 / 0.41 s (4.9×); 90%: 2.33 / 0.62 / 0.45 s (5.1×)
- **hang** (restart / token log / hot switch, p50): 10%: 120.35 / 120.23 / 120.06 s (1.0×); 25%: 120.79 / 120.32 / 120.14 s (1.0×); 50%: 121.38 / 120.43 / 120.28 s (1.0×); 75%: 121.98 / 120.56 / 120.40 s (1.0×); 90%: 122.33 / 120.62 / 120.45 s (1.0×)
- **hang_suspect** (restart / token log / hot switch, p50): 10%: 2.18 / 2.15 / 1.99 s (1.1×); 25%: 2.30 / 2.15 / 1.99 s (1.2×); 50%: 2.96 / 2.17 / 2.03 s (1.5×); 75%: 3.58 / 2.30 / 2.12 s (1.7×); 90%: 3.59 / 2.38 / 2.19 s (1.6×)
- No-crash overhead of checkpointing every 256 tokens: 0.00% (target < 5%); the token log costs about 0.
- Restart redoes every token decoded before the crash, so its gap to hot switching grows linearly with the crash point. After a hang, detection dominates every strategy.

## 5b. RQ3: long reasoning answer (400 prompt + 2000 answer tokens, large model)

Recovery time from failure to the next new token. *crash*: engine process dies, the stream resets (~5 ms). *hang*: worker stops responding; T3 notices at its 120 s read timeout. *hang_suspect*: if the proxy aborted when gossip marks the worker SUSPECT (measured in §2). *none* fails the request: every token not yet produced is lost.

| crash at | strategy   | crash p50 s | crash p99 s | hang p50 s | hang p99 s | hang_suspect p50 s | hang_suspect p99 s | prefill redone | decode redone | wasted GPU s | lost tok | repeated tok |
|----------|------------|-------------|-------------|------------|------------|--------------------|--------------------|----------------|---------------|--------------|----------|--------------|
|      10% |       none |      failed |      failed |     failed |     failed |             failed |             failed |            400 |           197 |         3.53 |     1803 |            0 |
|      10% |    restart |        3.51 |        5.15 |     123.51 |     125.14 |               5.14 |               7.10 |            400 |           194 |         3.49 |        0 |          194 |
|      10% |  token_log |        1.58 |        1.92 |     121.58 |     121.92 |               3.32 |               3.87 |            596 |             0 |         1.56 |        0 |            0 |
|      10% | hot_switch |        0.45 |        0.77 |     120.45 |     120.77 |               2.21 |               2.73 |            138 |             0 |         0.36 |        0 |            0 |
|      25% |       none |      failed |      failed |     failed |     failed |             failed |             failed |            400 |           499 |         7.34 |     1501 |            0 |
|      25% |    restart |        7.38 |        8.94 |     127.38 |     128.94 |               8.89 |              10.89 |            400 |           501 |         7.36 |        0 |          501 |
|      25% |  token_log |        2.39 |        2.71 |     122.38 |     122.70 |               4.07 |               4.66 |            903 |             0 |         2.37 |        0 |            0 |
|      25% | hot_switch |        0.49 |        0.82 |     120.49 |     120.81 |               2.26 |               2.77 |            136 |             0 |         0.36 |        0 |            0 |
|      50% |       none |      failed |      failed |     failed |     failed |             failed |             failed |            400 |          1000 |        13.65 |      999 |            0 |
|      50% |    restart |       13.67 |       15.24 |     133.66 |     135.24 |              15.24 |              17.18 |            400 |          1000 |        13.65 |        0 |         1000 |
|      50% |  token_log |        3.69 |        4.02 |     123.69 |     124.02 |               5.41 |               5.97 |           1400 |             0 |         3.67 |        0 |            0 |
|      50% | hot_switch |        0.58 |        0.92 |     120.58 |     120.91 |               2.37 |               2.88 |            137 |             0 |         0.36 |        0 |            0 |
|      75% |       none |      failed |      failed |     failed |     failed |             failed |             failed |            400 |          1498 |        19.92 |      501 |            0 |
|      75% |    restart |       19.97 |       21.54 |     139.96 |     141.54 |              21.57 |              23.49 |            400 |          1500 |        19.95 |        0 |         1500 |
|      75% |  token_log |        5.01 |        5.34 |     125.00 |     125.33 |               6.75 |               7.29 |           1902 |             0 |         4.99 |        0 |            0 |
|      75% | hot_switch |        0.68 |        1.02 |     120.67 |     121.01 |               2.46 |               2.97 |            141 |             0 |         0.37 |        0 |            0 |
|      90% |       none |      failed |      failed |     failed |     failed |             failed |             failed |            400 |          1798 |        23.70 |      202 |            0 |
|      90% |    restart |       23.75 |       25.31 |     143.74 |     145.30 |              25.33 |              27.23 |            400 |          1800 |        23.73 |        0 |         1800 |
|      90% |  token_log |        5.78 |        6.12 |     125.77 |     126.11 |               7.53 |               8.07 |           2195 |             0 |         5.76 |        0 |            0 |
|      90% | hot_switch |        0.76 |        1.07 |     120.75 |     121.06 |               2.48 |               3.02 |            155 |             0 |         0.41 |        0 |            0 |

No-crash overhead of checkpointing:

| model | checkpoint every | hot_switch overhead % | token_log overhead % | final checkpoint MB |
|-------|------------------|-----------------------|----------------------|---------------------|
| large |               64 |                 12.10 |                 0.00 |              314.57 |
| large |              128 |                  5.85 |                 0.00 |              314.57 |
| large |              256 |                  2.73 |                 0.00 |              314.57 |
| large |              512 |                  1.17 |                 0.00 |              314.57 |
| large |             1024 |                  0.39 |                 0.00 |              314.57 |

**Findings**

- **crash** (restart / token log / hot switch, p50): 10%: 3.51 / 1.58 / 0.45 s (7.8×); 25%: 7.38 / 2.39 / 0.49 s (15.0×); 50%: 13.67 / 3.69 / 0.58 s (23.5×); 75%: 19.97 / 5.01 / 0.68 s (29.4×); 90%: 23.75 / 5.78 / 0.76 s (31.3×)
- **hang** (restart / token log / hot switch, p50): 10%: 123.51 / 121.58 / 120.45 s (1.0×); 25%: 127.38 / 122.38 / 120.49 s (1.1×); 50%: 133.66 / 123.69 / 120.58 s (1.1×); 75%: 139.96 / 125.00 / 120.67 s (1.2×); 90%: 143.74 / 125.77 / 120.75 s (1.2×)
- **hang_suspect** (restart / token log / hot switch, p50): 10%: 5.14 / 3.32 / 2.21 s (2.3×); 25%: 8.89 / 4.07 / 2.26 s (3.9×); 50%: 15.24 / 5.41 / 2.37 s (6.4×); 75%: 21.57 / 6.75 / 2.46 s (8.8×); 90%: 25.33 / 7.53 / 2.48 s (10.2×)
- No-crash overhead of checkpointing every 256 tokens: 2.73% (target < 5%); the token log costs about 0.
- Restart redoes every token decoded before the crash, so its gap to hot switching grows linearly with the crash point. After a hang, detection dominates every strategy.

## 6. Metric checklist

| metric                                 | result                                                                                                      | source                        |
|----------------------------------------|-------------------------------------------------------------------------------------------------------------|-------------------------------|
|                         TTFT p50 / P99 |                                                                          hybrid at load 0.8: 1.01 / 13.69 s |            simulated (§3, §4) |
|                  E2E latency p50 / P99 |                                                                          hybrid at load 0.8: 2.73 / 16.30 s |            simulated (§3, §4) |
|                             Throughput |                                                                   hybrid at load 0.8: 2.06 req/s, 270 tok/s |            simulated (§3, §4) |
|              Share sent to large model |                                                                 heuristic: 19%, learned: 99% (correct: 50%) |        measured on GSM8K (§1) |
|                        Router accuracy |                                                                                heuristic: 59%, learned: 51% |        measured on GSM8K (§1) |
|                        Router overhead |                                                                heuristic: 0.01 ms p50, learned: 3.74 ms p50 | measured on this machine (§1) |
|     Recovery time (detection + resume) |                                               long answer, crash at 50%: hot switch 0.58 s, restart 13.67 s |                simulated (§5) |
|    Wasted GPU work (tokens recomputed) |                               long answer at 50%: restart 1000 decode + 400 prefill; hot switch 137 prefill |                simulated (§5) |
|     Lost or repeated tokens (target 0) | token log and hot switch 0; restart repeats every token already streamed; none loses the rest of the answer |                simulated (§5) |
| Overhead with no crashes (target < 5%) |                                                            checkpoint every 256 tokens: 2.73% (long answer) |                simulated (§5) |
|                      Failure detection |                                                                kill: SUSPECT after 0.44 s p50; hang: 1.93 s |  measured on real agents (§2) |
|                        Answer accuracy |                                                                       not covered: needs real model outputs |                             - |

## Caveats

- Everything except the router evaluation and the gossip section is simulated. Engine speeds come from `--engine-profile`.
- The simulator gives every engine its own GPU. The homelab's six share one, so its real capacity is lower.
- Answer accuracy needs real model outputs on GSM8K; nothing here measures it.
- A hung worker is detected only by the agent's 120 s read timeout today. The 'hang, abort on SUSPECT' scenario shows what aborting the stream when gossip suspects the worker would give.
- Workload sizes for RQ3: GSM8K hard questions average 66 prompt + 189 answer tokens, under one 256-token checkpoint interval; the long-answer section shows a reasoning-model-sized answer.
