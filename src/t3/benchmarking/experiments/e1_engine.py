"""E1 engine baseline: what one llama-server delivers on this hardware.

Streams requests straight to each engine (no T3 in the path), sweeping prompt
length x concurrency, with a fixed output length. Each step is a closed loop:
`concurrency` requests in flight until `requests` have finished.
"""

from t3.benchmarking.analysis import summarize
from t3.benchmarking.clients import engine_chat, erase_slots
from t3.benchmarking.experiments.common import experiment_run, load_fixed, step
from t3.benchmarking.live import LIVE
from t3.benchmarking.loadgen import Recorder, closed_loop, cycle_items


def add_arguments(p):

    p.add_argument("--nodes", nargs="+", help="node ids (default: all)")
    p.add_argument("--lengths", nargs="+", type=int, default=[256, 1024, 4096],
                   help="prompt lengths in tokens; needs fixed-<N>.jsonl")
    p.add_argument("--concurrency", nargs="+", type=int, default=[1, 2, 4, 8])
    p.add_argument("--requests", type=int, default=0,
                   help="requests per step (default: max(6, 3 x concurrency))")
    p.add_argument("--repeat", type=int, default=3)
    p.add_argument("--warmup", type=int, default=2, help="unrecorded requests per node")
    p.add_argument("--max-tokens", type=int, default=128)
    p.add_argument("--no-ignore-eos", action="store_true",
                   help="let generation stop early at end-of-sequence")
    p.add_argument("--temperature", type=float, default=None)
    p.add_argument("--fixed-dir", help="directory with fixed-<N>.jsonl")


def run(cluster, args):

    nodes = cluster.pick(args.nodes)
    sets = {n: load_fixed(cluster, n, args.fixed_dir) for n in args.lengths}
    options = {
        "max_tokens": args.max_tokens,
        "ignore_eos": not args.no_ignore_eos,
        "temperature": args.temperature,
    }
    params = {**vars(args), "nodes": [n.id for n in nodes]}
    params.pop("func", None)
    summaries = []

    with experiment_run(cluster, "e1", params, args.tag) as r:
        recorder = Recorder(r)

        for node in nodes:
            warm = cycle_items(sets[args.lengths[0]], seed=99)
            for _ in range(args.warmup):
                engine_chat(node.engine, next(warm)["text"], target=f"engine:{node.id}", **options)

            for length in args.lengths:
                for concurrency in args.concurrency:
                    for rep in range(args.repeat):
                        n_requests = args.requests or max(6, 3 * concurrency)
                        fields = {"node": node.id, "prompt_tokens": length,
                                  "concurrency": concurrency, "rep": rep,
                                  "step": f"{node.id}/{length}/c{concurrency}/r{rep}"}
                        step(r, **fields)
                        erase_slots(node.engine)
                        LIVE.concurrency.labels("e1").set(concurrency)

                        def send(item, f, node=node):
                            return engine_chat(node.engine, item["text"],
                                               target=f"engine:{node.id}", record=f, **options)

                        records = closed_loop(
                            send, cycle_items(sets[length], seed=rep),
                            concurrency=concurrency, requests=n_requests,
                            recorder=recorder, fields=fields,
                        )
                        summaries.append({**fields, **summarize(records)})

        LIVE.concurrency.labels("e1").set(0)
        r.write_json("summary.json", summaries)

    return r
