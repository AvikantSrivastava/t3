# T3 simulation report

Generated 2026-12-10 01:25 UTC by `uv run bench/simulate.py` in 97 s.

## Setup

- **Workload:** 100 GSM8K test questions (50 easy with ≤ 2 solution steps → small model; 50 hard with ≥ 5 steps → large model), frozen in `gsm8k_subset.jsonl`. Prompt tokens ≈ 1.3 × words; answer tokens = GSM8K solution tokens × 2.0.
- **Cluster (simulated):** small:3,large:3, 4 slots per engine; small model 10 ms/step and 6000 prefill tok/s, large 30 ms/step and 2000 tok/s (assumed defaults; calibrate with `calibrate_engine.py`). Ideal capacity 3.41 req/s; loads are fractions of it.
- **Simulation:** 600 s per run, mean of 3 seed(s) per cell. Real agent code decides hybrid routing (`select_worker`); load is gossiped as in the agent (metrics every 2 s, gossip every 1 s, never routing to its own engine).

## 1. Router error on GSM8K (router accuracy and overhead)

| classifier | n   | tier accuracy % | error % | hard→small % | easy→large % | sent to large % | latency p50 ms | latency p99 ms |
|------------|-----|-----------------|---------|--------------|--------------|-----------------|----------------|----------------|
|  heuristic | 100 |           59.00 |   41.00 |        72.00 |        10.00 |           19.00 |           0.01 |           0.03 |
|    learned | 100 |           51.00 |   49.00 |         0.00 |        98.00 |           99.00 |           3.98 |           7.23 |

| classifier | easy → small | easy → large | hard → small | hard → large | labels                             |
|------------|--------------|--------------|--------------|--------------|------------------------------------|
|  heuristic |           45 |            5 |           36 |           14 | COMPLEX: 19, MEDIUM: 78, SIMPLE: 3 |
|    learned |            1 |           49 |            0 |           50 |           REASONING: 99, SIMPLE: 1 |

## 2. Gossip, measured on real agents

**kill** (SIGKILL: refused connections), 3 nodes, 5 trials

| metric              | p50  | p99  |
|---------------------|------|------|
| load signal age (s) | 1.14 | 2.07 |
|   suspect_first (s) | 0.55 | 0.85 |
|     suspect_all (s) | 0.75 | 1.02 |
|      dead_first (s) | 3.56 | 3.86 |
|        dead_all (s) | 4.03 | 4.07 |

**hang** (SIGSTOP: timeouts), 3 nodes, 5 trials

| metric              | p50  | p99  |
|---------------------|------|------|
| load signal age (s) | 1.14 | 2.08 |
|   suspect_first (s) | 1.08 | 1.99 |
|     suspect_all (s) | 1.99 | 2.03 |
|      dead_first (s) | 5.09 | 6.02 |
|        dead_all (s) | 5.54 | 6.05 |

## 3. RQ1: complexity and gossiped load together vs either alone

`labels`: *correct* uses each question's true difficulty, isolating the routing signals; *learned* uses the learned classifier's actual labels.

| load | policy          | labels  | TTFT p50 s | TTFT p99 s | E2E p50 s | E2E p99 s | req/s | tok/s  | fail % | to large % | hard→small % | easy→large % |
|------|-----------------|---------|------------|------------|-----------|-----------|-------|--------|--------|------------|--------------|--------------|
| 0.50 |     round_robin |       - |       0.02 |       1.58 |      2.19 |     11.95 |  1.75 | 228.84 |   0.00 |      50.07 |        49.58 |        49.73 |
| 0.50 |       load_only |       - |       0.02 |       1.52 |      1.84 |     11.01 |  1.76 | 228.82 |   0.00 |      37.23 |        63.29 |        37.72 |
| 0.50 | complexity_only | correct |       0.02 |       3.03 |      1.36 |     12.97 |  1.75 | 228.27 |   0.00 |      48.25 |         0.00 |         0.00 |
| 0.50 | complexity_only | learned |       0.03 |       5.71 |      4.51 |     14.11 |  1.75 | 227.82 |   0.00 |      99.51 |         0.00 |        99.05 |
| 0.50 |          hybrid | correct |       0.02 |       2.87 |      1.36 |     12.76 |  1.75 | 228.03 |   0.00 |      48.25 |         0.00 |         0.00 |
| 0.50 |          hybrid | learned |       0.03 |       6.77 |      4.42 |     14.49 |  1.75 | 228.02 |   0.00 |      99.51 |         0.00 |        99.05 |
| 0.80 |     round_robin |       - |       0.02 |       2.86 |      2.30 |     12.60 |  2.77 | 360.08 |   0.00 |      50.02 |        50.28 |        50.27 |
| 0.80 |       load_only |       - |       0.02 |       4.98 |      1.83 |     11.96 |  2.77 | 360.08 |   0.00 |      33.63 |        63.88 |        31.24 |
| 0.80 | complexity_only | correct |       0.02 |      10.58 |      1.39 |     19.28 |  2.77 | 361.73 |   0.00 |      48.73 |         0.00 |         0.00 |
| 0.80 | complexity_only | learned |      50.64 |      99.81 |     55.66 |    105.06 |  2.43 | 317.76 |   0.00 |      99.11 |         0.00 |        98.27 |
| 0.80 |          hybrid | correct |       0.02 |       6.72 |      1.39 |     15.79 |  2.78 | 361.97 |   0.00 |      48.73 |         0.00 |         0.00 |
| 0.80 |          hybrid | learned |      50.91 |      92.24 |     55.98 |     97.71 |  2.43 | 317.39 |   0.00 |      99.11 |         0.00 |        98.27 |

**Findings**

- **Load 0.5:** hybrid vs complexity-only: TTFT P99 2.87 s vs 3.03 s, E2E P99 12.76 vs 12.97 s, throughput 1.75 vs 1.75 req/s. Hybrid vs load-only: E2E p50 1.36 vs 1.84 s; load-only sends 63% of hard questions to the small model. Round-robin: E2E p50 2.19 s, hard→small 50%.
- **Load 0.8:** hybrid vs complexity-only: TTFT P99 6.72 s vs 10.58 s, E2E P99 15.79 vs 19.28 s, throughput 2.78 vs 2.77 req/s. Hybrid vs load-only: E2E p50 1.39 vs 1.83 s; load-only sends 64% of hard questions to the small model. Round-robin: E2E p50 2.30 s, hard→small 50%.
- Hybrid has the lower TTFT P99 than complexity-only at 2 of 2 loads, at the same large-model share and with no hard questions on the small model. Load-only and round-robin trade quality for latency; only answer accuracy, which this report does not measure, can price that trade.

## 4. RQ2: learned classifier vs heuristic

Hybrid policy. Each question is routed by that classifier's real label, and the classifier's measured latency is added before routing.

| load | classifier | TTFT p50 s | TTFT p99 s | E2E p50 s | E2E p99 s | req/s | tok/s  | fail % | to large % | hard→small % | easy→large % |
|------|------------|------------|------------|-----------|-----------|-------|--------|--------|------------|--------------|--------------|
| 0.50 |     oracle |       0.02 |       2.87 |      1.36 |     12.76 |  1.75 | 228.03 |   0.00 |      48.25 |         0.00 |         0.00 |
| 0.50 |  heuristic |       0.02 |       0.11 |      1.15 |      9.52 |  1.75 | 228.46 |   0.00 |      18.68 |        72.64 |        10.59 |
| 0.50 |    learned |       0.03 |       6.77 |      4.42 |     14.49 |  1.75 | 228.02 |   0.00 |      99.51 |         0.00 |        99.05 |
| 0.80 |     oracle |       0.02 |       6.72 |      1.39 |     15.79 |  2.78 | 361.97 |   0.00 |      48.73 |         0.00 |         0.00 |
| 0.80 |  heuristic |       0.01 |       0.57 |      1.20 |      9.95 |  2.77 | 360.48 |   0.00 |      18.30 |        72.81 |         9.83 |
| 0.80 |    learned |      50.91 |      92.24 |     55.98 |     97.71 |  2.43 | 317.39 |   0.00 |      99.11 |         0.00 |        98.27 |

**Findings**

- **heuristic:** tier accuracy 59%, sends 72% of hard questions to the small model and 10% of easy ones to the large model; 0.01 ms per question (p99 0.03 ms).
- **learned:** tier accuracy 51%, sends 0% of hard questions to the small model and 98% of easy ones to the large model; 3.98 ms per question (p99 7.23 ms).
- **Load 0.5:** E2E p50 oracle 1.36 s, learned 4.42 s, heuristic 1.15 s; TTFT P99 2.87 / 6.77 / 0.11 s. Classifier latency is 0.09% of the learned arm's median E2E. With its current labels the learned classifier loses to the heuristic on median E2E even at zero latency.
- **Load 0.8:** E2E p50 oracle 1.39 s, learned 55.98 s, heuristic 1.20 s; TTFT P99 6.72 / 92.24 / 0.57 s. Classifier latency is 0.01% of the learned arm's median E2E. With its current labels the learned classifier loses to the heuristic on median E2E even at zero latency.
- On this subset the classifier's latency is negligible; its labels decide the outcome. A classifier that labels nearly everything one way turns hybrid routing into single-tier routing.

## 5a. RQ3: GSM8K hard question (66 prompt + 189 answer tokens, large model)

Recovery time from failure to the next new token. *crash*: engine process dies, the stream resets (~5 ms). *hang*: worker stops responding; T3 notices at its 120 s read timeout. *hang_suspect*: if the proxy aborted when gossip marks the worker SUSPECT (measured in §2). *none* fails the request: every token not yet produced is lost.

| crash at | strategy   | crash p50 s | crash p99 s | hang p50 s | hang p99 s | hang_suspect p50 s | hang_suspect p99 s | prefill redone | decode redone | wasted GPU s | lost tok | repeated tok |
|----------|------------|-------------|-------------|------------|------------|--------------------|--------------------|----------------|---------------|--------------|----------|--------------|
|      10% |       none |      failed |      failed |     failed |     failed |             failed |             failed |             66 |            16 |         0.63 |      173 |            0 |
|      10% |    restart |        0.56 |        5.39 |     120.55 |     125.39 |               2.09 |               7.34 |             66 |            13 |         0.52 |        0 |           13 |
|      10% |  token_log |        0.08 |        0.15 |     120.08 |     120.14 |               1.18 |               2.13 |             81 |             0 |         0.04 |        0 |            0 |
|      10% | hot_switch |        0.06 |        0.13 |     120.06 |     120.13 |               1.17 |               2.11 |             12 |             0 |         0.01 |        0 |            0 |
|      25% |       none |      failed |      failed |     failed |     failed |             failed |             failed |             66 |            46 |         1.74 |      143 |            0 |
|      25% |    restart |        1.86 |        6.51 |     121.86 |     126.51 |               3.21 |               8.42 |             66 |            48 |         1.82 |        0 |           48 |
|      25% |  token_log |        0.10 |        0.16 |     120.10 |     120.16 |               1.19 |               2.14 |            116 |             0 |         0.06 |        0 |            0 |
|      25% | hot_switch |        0.08 |        0.14 |     120.08 |     120.14 |               1.18 |               2.12 |             44 |             0 |         0.02 |        0 |            0 |
|      50% |       none |      failed |      failed |     failed |     failed |             failed |             failed |             66 |            95 |         3.57 |       94 |            0 |
|      50% |    restart |        3.61 |        7.07 |     123.60 |     127.06 |               4.96 |               9.05 |             66 |            95 |         3.57 |        0 |           95 |
|      50% |  token_log |        0.12 |        0.17 |     120.12 |     120.16 |               1.21 |               2.15 |            160 |             0 |         0.08 |        0 |            0 |
|      50% | hot_switch |        0.11 |        0.15 |     120.10 |     120.15 |               1.20 |               2.13 |             96 |             0 |         0.05 |        0 |            0 |
|      75% |       none |      failed |      failed |     failed |     failed |             failed |             failed |             66 |           140 |         5.24 |       49 |            0 |
|      75% |    restart |        5.36 |        7.07 |     125.35 |     127.06 |               6.74 |               9.05 |             66 |           142 |         5.32 |        0 |          142 |
|      75% |  token_log |        0.15 |        0.17 |     120.14 |     120.16 |               1.22 |               2.15 |            210 |             0 |         0.10 |        0 |            0 |
|      75% | hot_switch |        0.13 |        0.15 |     120.12 |     120.15 |               1.21 |               2.13 |            142 |             0 |         0.07 |        0 |            0 |
|      90% |       none |      failed |      failed |     failed |     failed |             failed |             failed |             66 |           168 |         6.28 |       21 |            0 |
|      90% |    restart |        6.40 |        7.07 |     126.39 |     127.06 |               7.82 |               9.05 |             66 |           170 |         6.36 |        0 |          170 |
|      90% |  token_log |        0.16 |        0.17 |     120.15 |     120.16 |               1.23 |               2.15 |            231 |             0 |         0.12 |        0 |            0 |
|      90% | hot_switch |        0.14 |        0.15 |     120.13 |     120.15 |               1.21 |               2.13 |            160 |             0 |         0.08 |        0 |            0 |

No-crash overhead of checkpointing:

| model | checkpoint every | hot_switch overhead % | token_log overhead % | final checkpoint MB |
|-------|------------------|-----------------------|----------------------|---------------------|
| large |               64 |                  1.78 |                 0.00 |               33.42 |
| large |              128 |                  1.01 |                 0.00 |               33.42 |
| large |              256 |                  0.00 |                 0.00 |               33.42 |
| large |              512 |                  0.00 |                 0.00 |               33.42 |
| large |             1024 |                  0.00 |                 0.00 |               33.42 |

**Findings**

- **crash** (restart / token log / hot switch, p50): 10%: 0.56 / 0.08 / 0.06 s (8.7×); 25%: 1.86 / 0.10 / 0.08 s (23.1×); 50%: 3.61 / 0.12 / 0.11 s (33.9×); 75%: 5.36 / 0.15 / 0.13 s (41.4×); 90%: 6.40 / 0.16 / 0.14 s (46.2×)
- **hang** (restart / token log / hot switch, p50): 10%: 120.55 / 120.08 / 120.06 s (1.0×); 25%: 121.86 / 120.10 / 120.08 s (1.0×); 50%: 123.60 / 120.12 / 120.10 s (1.0×); 75%: 125.35 / 120.14 / 120.12 s (1.0×); 90%: 126.39 / 120.15 / 120.13 s (1.1×)
- **hang_suspect** (restart / token log / hot switch, p50): 10%: 2.09 / 1.18 / 1.17 s (1.8×); 25%: 3.21 / 1.19 / 1.18 s (2.7×); 50%: 4.96 / 1.21 / 1.20 s (4.1×); 75%: 6.74 / 1.22 / 1.21 s (5.6×); 90%: 7.82 / 1.23 / 1.21 s (6.4×)
- No-crash overhead of checkpointing every 256 tokens: 0.00% (target < 5%); the token log costs about 0.
- Restart redoes every token decoded before the crash, so its gap to hot switching grows linearly with the crash point. After a hang, detection dominates every strategy.

## 5b. RQ3: long reasoning answer (400 prompt + 2000 answer tokens, large model)

Recovery time from failure to the next new token. *crash*: engine process dies, the stream resets (~5 ms). *hang*: worker stops responding; T3 notices at its 120 s read timeout. *hang_suspect*: if the proxy aborted when gossip marks the worker SUSPECT (measured in §2). *none* fails the request: every token not yet produced is lost.

| crash at | strategy   | crash p50 s | crash p99 s | hang p50 s | hang p99 s | hang_suspect p50 s | hang_suspect p99 s | prefill redone | decode redone | wasted GPU s | lost tok | repeated tok |
|----------|------------|-------------|-------------|------------|------------|--------------------|--------------------|----------------|---------------|--------------|----------|--------------|
|      10% |       none |      failed |      failed |     failed |     failed |             failed |             failed |            400 |           197 |         7.53 |     1803 |            0 |
|      10% |    restart |        7.46 |       12.29 |     127.45 |     132.29 |               8.98 |              14.24 |            400 |           194 |         7.42 |        0 |          194 |
|      10% |  token_log |        0.34 |        0.40 |     120.34 |     120.40 |               1.44 |               2.38 |            596 |             0 |         0.30 |        0 |            0 |
|      10% | hot_switch |        0.19 |        0.24 |     120.18 |     120.24 |               1.28 |               2.22 |            134 |             0 |         0.07 |        0 |            0 |
|      25% |       none |      failed |      failed |     failed |     failed |             failed |             failed |            400 |           499 |        18.76 |     1501 |            0 |
|      25% |    restart |       18.88 |       23.49 |     138.87 |     143.49 |              20.22 |              25.40 |            400 |           501 |        18.84 |        0 |          501 |
|      25% |  token_log |        0.49 |        0.55 |     120.49 |     120.55 |               1.59 |               2.53 |            903 |             0 |         0.45 |        0 |            0 |
|      25% | hot_switch |        0.24 |        0.29 |     120.24 |     120.28 |               1.33 |               2.27 |            132 |             0 |         0.07 |        0 |            0 |
|      50% |       none |      failed |      failed |     failed |     failed |             failed |             failed |            400 |          1000 |        37.40 |      999 |            0 |
|      50% |    restart |       37.44 |       42.09 |     157.44 |     162.09 |              38.79 |              43.88 |            400 |          1000 |        37.40 |        0 |         1000 |
|      50% |  token_log |        0.74 |        0.80 |     120.74 |     120.80 |               1.83 |               2.78 |           1400 |             0 |         0.70 |        0 |            0 |
|      50% | hot_switch |        0.33 |        0.38 |     120.32 |     120.37 |               1.41 |               2.35 |            129 |             0 |         0.06 |        0 |            0 |
|      75% |       none |      failed |      failed |     failed |     failed |             failed |             failed |            400 |          1498 |        55.93 |      501 |            0 |
|      75% |    restart |       56.04 |       60.69 |     176.04 |     180.69 |              57.43 |              62.49 |            400 |          1500 |        56.00 |        0 |         1500 |
|      75% |  token_log |        0.99 |        1.06 |     120.99 |     121.05 |               2.08 |               3.04 |           1902 |             0 |         0.95 |        0 |            0 |
|      75% | hot_switch |        0.41 |        0.46 |     120.40 |     120.46 |               1.50 |               2.44 |            127 |             0 |         0.06 |        0 |            0 |
|      90% |       none |      failed |      failed |     failed |     failed |             failed |             failed |            400 |          1798 |        67.09 |      202 |            0 |
|      90% |    restart |       67.20 |       71.81 |     187.20 |     191.81 |              68.62 |              73.65 |            400 |          1800 |        67.16 |        0 |         1800 |
|      90% |  token_log |        1.14 |        1.20 |     121.13 |     121.20 |               2.24 |               3.18 |           2195 |             0 |         1.10 |        0 |            0 |
|      90% | hot_switch |        0.47 |        0.51 |     120.46 |     120.50 |               1.55 |               2.49 |            145 |             0 |         0.07 |        0 |            0 |

No-crash overhead of checkpointing:

| model | checkpoint every | hot_switch overhead % | token_log overhead % | final checkpoint MB |
|-------|------------------|-----------------------|----------------------|---------------------|
| large |               64 |                 16.39 |                 0.00 |              314.57 |
| large |              128 |                  7.93 |                 0.00 |              314.57 |
| large |              256 |                  3.70 |                 0.00 |              314.57 |
| large |              512 |                  1.59 |                 0.00 |              314.57 |
| large |             1024 |                  0.53 |                 0.00 |              314.57 |

**Findings**

- **crash** (restart / token log / hot switch, p50): 10%: 7.46 / 0.34 / 0.19 s (39.7×); 25%: 18.88 / 0.49 / 0.24 s (77.5×); 50%: 37.44 / 0.74 / 0.33 s (114.8×); 75%: 56.04 / 0.99 / 0.41 s (136.7×); 90%: 67.20 / 1.14 / 0.47 s (143.9×)
- **hang** (restart / token log / hot switch, p50): 10%: 127.45 / 120.34 / 120.18 s (1.1×); 25%: 138.87 / 120.49 / 120.24 s (1.2×); 50%: 157.44 / 120.74 / 120.32 s (1.3×); 75%: 176.04 / 120.99 / 120.40 s (1.5×); 90%: 187.20 / 121.13 / 120.46 s (1.6×)
- **hang_suspect** (restart / token log / hot switch, p50): 10%: 8.98 / 1.44 / 1.28 s (7.0×); 25%: 20.22 / 1.59 / 1.33 s (15.3×); 50%: 38.79 / 1.83 / 1.41 s (27.4×); 75%: 57.43 / 2.08 / 1.50 s (38.3×); 90%: 68.62 / 2.24 / 1.55 s (44.4×)
- No-crash overhead of checkpointing every 256 tokens: 3.70% (target < 5%); the token log costs about 0.
- Restart redoes every token decoded before the crash, so its gap to hot switching grows linearly with the crash point. After a hang, detection dominates every strategy.

## 6. Metric checklist

| metric                                 | result                                                                                                      | source                        |
|----------------------------------------|-------------------------------------------------------------------------------------------------------------|-------------------------------|
|                         TTFT p50 / P99 |                                                                           hybrid at load 0.8: 0.02 / 6.72 s |            simulated (§3, §4) |
|                  E2E latency p50 / P99 |                                                                          hybrid at load 0.8: 1.39 / 15.79 s |            simulated (§3, §4) |
|                             Throughput |                                                                   hybrid at load 0.8: 2.78 req/s, 362 tok/s |            simulated (§3, §4) |
|              Share sent to large model |                                                                 heuristic: 19%, learned: 99% (correct: 50%) |        measured on GSM8K (§1) |
|                        Router accuracy |                                                                                heuristic: 59%, learned: 51% |        measured on GSM8K (§1) |
|                        Router overhead |                                                                heuristic: 0.01 ms p50, learned: 3.98 ms p50 | measured on this machine (§1) |
|     Recovery time (detection + resume) |                                               long answer, crash at 50%: hot switch 0.33 s, restart 37.44 s |                simulated (§5) |
|    Wasted GPU work (tokens recomputed) |                               long answer at 50%: restart 1000 decode + 400 prefill; hot switch 129 prefill |                simulated (§5) |
|     Lost or repeated tokens (target 0) | token log and hot switch 0; restart repeats every token already streamed; none loses the rest of the answer |                simulated (§5) |
| Overhead with no crashes (target < 5%) |                                                            checkpoint every 256 tokens: 3.70% (long answer) |                simulated (§5) |
|                      Failure detection |                                                                kill: SUSPECT after 0.55 s p50; hang: 1.08 s |  measured on real agents (§2) |
|                        Answer accuracy |                                                                       not covered: needs real model outputs |                             - |

## Caveats

- Everything except the router evaluation and the gossip section is simulated. Engine speeds are assumptions until replaced with `--engine-profile`: the homelab's large model is a 3B-active MoE and may decode about as fast as the 9B small model.
- The homelab runs llama-server with `-np 1` (one request per engine); pass `--slots 1` to match it.
- Answer accuracy needs real model outputs on GSM8K; nothing here measures it.
- A hung worker is detected only by the agent's 120 s read timeout today. The 'hang, abort on SUSPECT' scenario shows what aborting the stream when gossip suspects the worker would give.
- Workload sizes for RQ3: GSM8K hard questions average 66 prompt + 189 answer tokens, under one 256-token checkpoint interval; the long-answer section shows a reasoning-model-sized answer.
