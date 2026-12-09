"""E3 serving under load: how T3 behaves as offered load rises.

Open-loop Poisson arrivals at each rate for `duration` seconds, through the
gateway (target "t3"). The baseline (target "rr") sends the same requests
straight to the engines in round-robin order, with the body the agent would
send, so the only difference is T3's choice of engine and its path.
Real prompts from the pool, cycled in the same order for both targets.
"""

import itertools
import threading
import time

from t3.benchmarking.analysis import summarize
from t3.benchmarking.clients import engine_chat, gateway_query
from t3.benchmarking.experiments.common import experiment_run, load_pool, step
from t3.benchmarking.live import LIVE
from t3.benchmarking.loadgen import Recorder, cycle_items, open_loop


def add_arguments(p):

    p.add_argument("--rates", nargs="+", type=float, required=True,
                   help="arrival rates to step through, requests per second")
    p.add_argument("--duration", type=float, default=120, help="seconds per rate")
    p.add_argument("--cooldown", type=float, default=15, help="pause between rates")
    p.add_argument("--target", choices=["t3", "rr"], default="t3",
                   help="t3: through the gateway; rr: round robin straight to engines")
    p.add_argument("--nodes", nargs="+", help="engines for --target rr (default: all)")
    p.add_argument("--model-type", help="engines for --target rr: only this size")
    p.add_argument("--slo", type=float, default=30.0,
                   help="latency target in seconds for goodput")
    p.add_argument("--pool", help="prompt pool (default: results/workload/pool.jsonl)")
    p.add_argument("--max-prompt-tokens", type=int, default=4096)
    p.add_argument("--seed", type=int, default=0)


def sender(cluster, args):

    if args.target == "t3":
        if not cluster.gateway:
            raise SystemExit("--target t3 needs [cluster] gateway in the config")

        def send(item, fields):
            return gateway_query(cluster.gateway, item["text"], record=fields)

        return send, "gateway"

    nodes = cluster.pick(args.nodes, args.model_type)
    turn = itertools.cycle(nodes)
    lock = threading.Lock()

    def send(item, fields):
        with lock:
            node = next(turn)
        return engine_chat(node.engine, item["text"], target=f"engine:{node.id}",
                           record={**fields, "worker": node.id, "model_type": node.model_type},
                           stream=False)

    return send, "engines-rr"


def run(cluster, args):

    pool = [p for p in load_pool(cluster, args.pool)
            if p.get("tokens") is None or p["tokens"] <= args.max_prompt_tokens]
    send, target = sender(cluster, args)
    params = {k: v for k, v in vars(args).items() if k != "func"}
    summaries = []

    with experiment_run(cluster, "e3", params, args.tag) as r:
        recorder = Recorder(r)
        items = cycle_items(pool, seed=args.seed)

        for i, rate in enumerate(args.rates):
            fields = {"rate": rate, "target_kind": args.target, "step": f"rate-{rate}"}
            step(r, **fields)
            LIVE.offered_rate.labels("e3").set(rate)

            records = open_loop(send, items, rate=rate, duration=args.duration,
                                recorder=recorder, fields=fields, seed=args.seed + i)
            LIVE.offered_rate.labels("e3").set(0)
            summaries.append({**fields, "target": target, **summarize(records, slo_s=args.slo)})
            r.write_json("summary.json", summaries)

            if i + 1 < len(args.rates):
                time.sleep(args.cooldown)

    return r
