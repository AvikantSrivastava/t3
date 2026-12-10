"""Load-test a running T3 deployment through the gateway (or one agent's
/route): end-to-end latency, throughput and errors, at a fixed offered rate.

The serving path is not streaming yet, so time to first token is not
observable here; it equals end-to-end latency until the agent streams.

No-crash overhead (target < 5%) is an A/B: run once with the feature off and
once on, then compare:

    uv run bench/loadtest.py --rate 2 --duration 120 --json off.json
    uv run bench/loadtest.py --rate 2 --duration 120 --json on.json
    uv run bench/loadtest.py --compare off.json on.json
"""

import argparse
import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from benchlib import p50, p99, print_table, write_json

PROMPTS = {
    "simple": [
        "What is the capital of France?",
        "Translate 'good morning' into Spanish.",
        "Give me a synonym for happy.",
    ],
    "hard": [
        "Prove that there are infinitely many primes, then explain why the proof"
        " does not extend to twin primes.",
        "Design a fault-tolerant key-value store across three regions and explain"
        " the consistency trade-offs step by step.",
        "Derive the gradient of softmax cross-entropy and explain its numerical"
        " stability issues.",
    ],
}


def one(url, path, query, timeout):

    started = time.perf_counter()
    try:
        r = requests.post(f"{url}{path}", json=query, timeout=timeout)
        status = r.status_code
    except requests.RequestException:
        status = "error"
    return {"latency": time.perf_counter() - started, "status": status}


def run(args):

    rng = random.Random(args.seed)
    results, lock = [], threading.Lock()

    def task(text, sent):
        query = {"text": text, "max_tokens": args.max_tokens}
        r = one(args.url, args.path, query, args.timeout)
        r["sent"] = sent
        with lock:
            results.append(r)

    started = time.perf_counter()
    with ThreadPoolExecutor(args.max_in_flight) as pool:
        next_at = 0.0
        while next_at < args.duration:
            delay = started + next_at - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            kind = "hard" if rng.random() < args.hard_share else "simple"
            pool.submit(task, rng.choice(PROMPTS[kind]), next_at)
            next_at += rng.expovariate(args.rate)

    wall = time.perf_counter() - started
    ok = [r for r in results if r["status"] == 200]
    statuses = {}
    for r in results:
        statuses[str(r["status"])] = statuses.get(str(r["status"]), 0) + 1

    return {
        "sent": len(results),
        "ok": len(ok),
        "statuses": statuses,
        "e2e_p50": p50([r["latency"] for r in ok]),
        "e2e_p99": p99([r["latency"] for r in ok]),
        "req_s": len(ok) / wall,
        "latencies": [r["latency"] for r in ok],
    }


def compare(a_path, b_path):

    rows = []
    for path in (a_path, b_path):
        with open(path) as f:
            rows.append({"run": path, **json.load(f)["summary"]})

    for key in ("e2e_p50", "e2e_p99"):
        rows[1][f"{key}_overhead_%"] = 100 * (rows[1][key] / rows[0][key] - 1)
    rows[1]["req_s_overhead_%"] = 100 * (1 - rows[1]["req_s"] / rows[0]["req_s"])

    print_table(
        rows,
        [("run", "run"), ("E2E p50", "e2e_p50"), ("E2E p99", "e2e_p99"),
         ("req/s", "req_s"), ("p50 +%", "e2e_p50_overhead_%"),
         ("p99 +%", "e2e_p99_overhead_%"), ("throughput -%", "req_s_overhead_%")],
        title="Overhead of the second run over the first (target < 5%)",
    )


def main():

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:7000")
    parser.add_argument("--path", default="/query", help="/query (gateway) or /route (agent)")
    parser.add_argument("--rate", type=float, default=0.05, help="requests/s, Poisson")
    parser.add_argument("--duration", type=float, default=60)
    parser.add_argument("--hard-share", type=float, default=0.25)
    parser.add_argument("--max-tokens", type=int, default=1024, help="answer length limit")
    parser.add_argument("--max-in-flight", type=int, default=256)
    parser.add_argument("--timeout", type=float, default=900)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--compare", nargs=2, metavar=("BASELINE", "CANDIDATE"))
    parser.add_argument("--json")
    args = parser.parse_args()

    if args.compare:
        return compare(*args.compare)

    summary = run(args)
    latencies = summary.pop("latencies")

    print_table(
        [summary],
        [("sent", "sent"), ("ok", "ok"), ("E2E p50 s", "e2e_p50"),
         ("E2E p99 s", "e2e_p99"), ("req/s", "req_s")],
        title=f"{args.url}{args.path} at {args.rate} req/s",
    )
    print(f"statuses: {summary['statuses']}")

    write_json(args.json, {"args": vars(args), "summary": summary, "latencies": latencies})


if __name__ == "__main__":
    main()
