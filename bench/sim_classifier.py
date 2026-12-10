"""RQ2: is a learned complexity classifier worth its added latency compared
with a heuristic?

1. Times a concrete keyword-and-length heuristic (below) on sample prompts.
   With --measure-learned it also times the agent's real classifier
   (t3.routing.infrastructure.complexity_classifier; needs
   `uv sync --extra routing` and downloads the model on first use).
2. Runs the cluster simulation from sim_routing.py under the hybrid policy,
   once per classifier setting. Every run sees the same requests, and the
   requests a classifier gets wrong are nested by error rate, so differences
   come from the classifier, not from noise.
3. Reports, for each pair of error rates, the break-even latency: the slowest
   the learned classifier can be and still beat the heuristic on median E2E.

Classifier accuracy is not measured here, so error rates are swept rather than
assumed. Once you know the real ones, read off the matching cell.

    uv run bench/sim_classifier.py
    uv run bench/sim_classifier.py --measure-learned
    uv run bench/sim_classifier.py --loads 0.9 --learned-errors 0.05 0.1
"""

import re
import statistics
import time

from benchlib import p50, p99, print_table, write_json
from sim_routing import build_parser, capacity, load_profile, simulate

PROMPTS = [
    "What is the capital of France?",
    "Translate 'good morning' into Spanish.",
    "Give me a synonym for happy.",
    "Summarize the plot of Hamlet in two sentences.",
    "Write a haiku about autumn.",
    "List three uses for baking soda.",
    "Prove that there are infinitely many primes, then explain why the proof"
    " does not extend to twin primes.",
    "Design a fault-tolerant key-value store across three regions and explain"
    " the consistency trade-offs step by step.",
    "Derive the gradient of softmax cross-entropy and explain its numerical"
    " stability issues.",
    "Write a Python function that parses ISO 8601 durations, with tests.",
    "Compare Raft and Paxos for a five-node cluster under network partitions.",
    "A train leaves at 3pm going 60 mph; another at 4pm going 80 mph."
    " When does the second catch up? Show your reasoning.",
]

REASONING = re.compile(
    r"\b(prove|proof|derive|step[- ]by[- ]step|show your (work|reasoning)|why)\b", re.I
)
COMPLEX = re.compile(
    r"\b(design|architect|implement|function|code|algorithm|compare|trade-?offs?"
    r"|analy[sz]e|optimi[sz]e|debug|explain)\b",
    re.I,
)


def heuristic_label(text):
    """Cheap complexity guess from cue words and length. Same labels as the
    learned classifier, so required_model_type() maps either one."""

    words = len(text.split())

    if REASONING.search(text):
        return "REASONING"
    if COMPLEX.search(text) or words > 60:
        return "COMPLEX"
    if words > 20:
        return "MEDIUM"
    return "SIMPLE"


def time_calls(fn, prompts, repeats):

    for text in prompts:  # warm up (and load the model)
        fn(text)

    samples = []
    for _ in range(repeats):
        for text in prompts:
            started = time.perf_counter()
            fn(text)
            samples.append((time.perf_counter() - started) * 1000)
    return samples


def measure(args):

    rows = []
    h = time_calls(heuristic_label, PROMPTS, args.repeats)
    rows.append({"classifier": "heuristic", "p50_ms": p50(h), "p50_us": 1000 * p50(h), "p99_us": 1000 * p99(h)})

    if args.measure_learned:
        try:
            from t3.routing.infrastructure.complexity_classifier import classify_query
        except ImportError as exc:
            print(f"Learned classifier unavailable ({exc}); run `uv sync --extra routing`")
        else:
            try:
                ms = time_calls(classify_query, PROMPTS, args.repeats)
            except ImportError as exc:
                print(f"Learned classifier unavailable ({exc}); run `uv sync --extra routing`")
            else:
                rows.append({"classifier": "learned", "p50_ms": p50(ms), "p50_us": 1000 * p50(ms), "p99_us": 1000 * p99(ms)})
                args.learned_ms = sorted({*args.learned_ms, round(p50(ms), 1)})

    print_table(
        rows,
        [("classifier", "classifier"), ("p50 µs", "p50_us"), ("p99 µs", "p99_us")],
        title=f"Measured classifier latency ({len(PROMPTS)} prompts x {args.repeats})",
    )
    return rows


def run(args, load, ms, error, cap):
    """Mean over seeds of the hybrid-policy summary."""

    results = []
    for seed in range(args.seed, args.seed + args.seeds):
        sim_args = build_parser().parse_args([])
        for key in ("topology", "slots", "batch_penalty", "metrics_interval",
                    "gossip_interval", "fanout", "duration", "warmup", "include_self"):
            setattr(sim_args, key, getattr(args, key))
        sim_args.seed = seed
        results.append(simulate(sim_args, "hybrid", load, (ms, error), cap))

    return {k: statistics.fmean(r[k] for r in results) for k in results[0]}


def break_even(args, load, learned_error, heuristic, cap, cache):
    """Largest learned-classifier latency (ms) that still beats the heuristic
    on median E2E. Bisection; E2E rises with latency."""

    target = heuristic["e2e_p50"]

    def wins(ms):
        key = (load, learned_error, ms)
        if key not in cache:
            cache[key] = run(args, load, ms, learned_error, cap)
        return cache[key]["e2e_p50"] < target

    if not wins(0.0):
        return "never"
    hi = args.max_ms
    if wins(hi):
        return f">{hi:g}"

    lo = 0.0
    while hi - lo > max(1.0, lo * 0.05):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if wins(mid) else (lo, mid)
    return round(lo)


def main():

    parser = build_parser()
    parser.description = __doc__.splitlines()[0]
    parser.set_defaults(loads=[0.6, 0.9])
    parser.add_argument("--learned-ms", type=float, nargs="+", default=[10, 30, 100, 300],
                        help="learned classifier latencies to report in detail")
    parser.add_argument("--learned-errors", type=float, nargs="+", default=[0.05, 0.10, 0.15])
    parser.add_argument("--heuristic-errors", type=float, nargs="+", default=[0.15, 0.25, 0.35])
    parser.add_argument("--heuristic-ms", type=float, default=None,
                        help="default: the measured heuristic latency")
    parser.add_argument("--max-ms", type=float, default=2000,
                        help="upper bound for the break-even search")
    parser.add_argument("--seeds", type=int, default=3, help="runs averaged per cell")
    parser.add_argument("--repeats", type=int, default=50)
    parser.add_argument("--measure-learned", action="store_true")
    args = parser.parse_args()

    if args.engine_profile:
        load_profile(args.engine_profile)

    measured = measure(args)
    if args.heuristic_ms is None:
        args.heuristic_ms = measured[0]["p50_ms"]

    cap = capacity(args.topology, args.slots, args.batch_penalty)
    print(f"\nTopology {args.topology}: ideal capacity ≈ {cap:.2f} req/s,"
          f" {args.seeds} seeds per cell", flush=True)

    detail, frontier, cache = [], [], {}

    for load in args.loads:
        oracle = run(args, load, 0.0, 0.0, cap)
        detail.append({"load": load, "classifier": "oracle", **oracle})

        heuristics = {}
        for he in args.heuristic_errors:
            heuristics[he] = run(args, load, args.heuristic_ms, he, cap)
            detail.append({"load": load, "classifier": f"heuristic {he:.0%}", **heuristics[he]})

        for le in args.learned_errors:
            for ms in args.learned_ms:
                cache[(load, le, ms)] = r = run(args, load, ms, le, cap)
                detail.append({"load": load, "classifier": f"learned {le:.0%} {ms:g}ms", **r})

            row = {"load": load, "learned_error": f"{le:.0%}"}
            for he, h in heuristics.items():
                row[f"h{he}"] = break_even(args, load, le, h, cap, cache)
            frontier.append(row)
            print(".", end="", flush=True)
    print()

    print_table(
        detail,
        [("load", "load"), ("classifier", "classifier"), ("TTFT p50", "ttft_p50"),
         ("TTFT p99", "ttft_p99"), ("E2E p50", "e2e_p50"), ("E2E p99", "e2e_p99"),
         ("req/s", "req_s"), ("large %", "large_%"), ("hard→small %", "hard_on_small_%"),
         ("easy→large %", "easy_on_large_%")],
        title="Hybrid policy by classifier (seconds; mean over seeds)",
    )

    print_table(
        frontier,
        [("load", "load"), ("learned error", "learned_error")]
        + [(f"vs heuristic {he:.0%}", f"h{he}") for he in args.heuristic_errors],
        title="Break-even: max learned-classifier latency (ms) that still beats"
        " the heuristic on median E2E",
    )

    write_json(args.json, {"args": vars(args), "measured": measured,
                           "detail": detail, "frontier": frontier})


if __name__ == "__main__":
    main()
