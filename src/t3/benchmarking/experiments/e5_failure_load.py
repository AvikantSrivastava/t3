"""E5 failure under load: what a node failure costs live traffic.

Open-loop load through the gateway at a fixed rate; one node's container is
killed `--kill-at` seconds in and, optionally, restarted at `--restart-at`.
The membership poller runs alongside, so the timeline shows when gossip
noticed. Numbers: errors after the kill, the error window, and how long until
latency is back to its pre-kill level.
"""

import threading

from t3.benchmarking.analysis import failure_window, summarize, timeline
from t3.benchmarking.collect import MembershipPoller
from t3.benchmarking.experiments.common import experiment_run, load_pool, step
from t3.benchmarking.experiments.e3_load import sender
from t3.benchmarking.faults import Containers
from t3.benchmarking.live import LIVE
from t3.benchmarking.loadgen import Recorder, cycle_items, open_loop
from t3.benchmarking.results import read_jsonl


def add_arguments(p):

    p.add_argument("--rate", type=float, required=True, help="requests per second")
    p.add_argument("--duration", type=float, default=240)
    p.add_argument("--victim", required=True, help="node id to kill")
    p.add_argument("--kill-at", type=float, default=60)
    p.add_argument("--restart-at", type=float, default=None,
                   help="seconds after start to restart the victim (default: never)")
    p.add_argument("--target", choices=["t3", "rr"], default="t3")
    p.add_argument("--nodes", nargs="+", help="engines for --target rr (default: all)")
    p.add_argument("--model-type")
    p.add_argument("--pool")
    p.add_argument("--max-prompt-tokens", type=int, default=4096)
    p.add_argument("--bucket", type=float, default=5.0, help="timeline bucket, s")
    p.add_argument("--seed", type=int, default=0)


def run(cluster, args):

    victim = cluster.node(args.victim)
    pool = [p for p in load_pool(cluster, args.pool)
            if p.get("tokens") is None or p["tokens"] <= args.max_prompt_tokens]
    send, target = sender(cluster, args)
    containers = Containers(cluster.runtime)
    params = {k: v for k, v in vars(args).items() if k != "func"}

    with experiment_run(cluster, "e5", params, args.tag) as r:
        containers.run = r
        recorder = Recorder(r)
        timers = [threading.Timer(args.kill_at, containers.kill, [victim])]
        if args.restart_at is not None:
            timers.append(threading.Timer(args.restart_at, containers.start, [victim]))

        fields = {"rate": args.rate, "target_kind": args.target, "step": "load"}
        step(r, **fields)

        with MembershipPoller(r, cluster.nodes):
            LIVE.offered_rate.labels("e5").set(args.rate)
            for timer in timers:
                timer.start()
            try:
                records = open_loop(send, cycle_items(pool, seed=args.seed), rate=args.rate,
                                    duration=args.duration, recorder=recorder, fields=fields,
                                    seed=args.seed)
            finally:
                for timer in timers:
                    timer.cancel()
                LIVE.offered_rate.labels("e5").set(0)

        events = read_jsonl(r.dir / "events.jsonl")
        kill = next((e for e in events if e["kind"] == "kill"), None)
        start_t = min(rec["sent_at"] for rec in records) if records else r.started_at

        r.write_json(
            "summary.json",
            {
                "target": target,
                "overall": summarize(records),
                "failure": failure_window(records, kill["t"], args.bucket) if kill else None,
                "kill_at_s": kill["t"] - start_t if kill else None,
                "timeline": timeline(records, start_t, args.bucket),
            },
        )

    return r
