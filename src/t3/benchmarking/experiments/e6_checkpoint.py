"""E6 checkpoint restore vs. recompute: when is moving a KV cache faster than
prefilling the prompt again?

Uses kvbench's measurement (src/t3/devtools/kvbench.py) unchanged, on real
prompts cut to fixed token lengths: erase the slot on both engines, run the
prompt cold on the source, checkpoint the slot through the source agent,
restore it on the target through the target agent, run it warm there.
"""

import argparse
import logging

from t3.benchmarking.analysis import median
from t3.benchmarking.experiments.common import experiment_run, load_fixed, step

logger = logging.getLogger(__name__)


def add_arguments(p):

    p.add_argument("--lengths", nargs="+", type=int, default=[256, 1024, 2048, 4096, 8192])
    p.add_argument("--per-length", type=int, default=5, help="different prompts per length")
    p.add_argument("--repeat", type=int, default=3, help="runs per prompt")
    p.add_argument("--source", help="node id to checkpoint from (default: first node)")
    p.add_argument("--target", help="node id to restore onto (default: second node)")
    p.add_argument("--slot", type=int, default=0)
    p.add_argument("--max-tokens", type=int, default=16)
    p.add_argument("--gbps", nargs="+", type=float, default=[1, 10, 25, 100])
    p.add_argument("--fixed-dir")


def run(cluster, args):

    from t3.devtools import kvbench

    if len(cluster.nodes) < 2 and not (args.source and args.target):
        raise SystemExit("E6 needs two nodes")

    source = cluster.node(args.source) if args.source else cluster.nodes[0]
    target = cluster.node(args.target) if args.target else cluster.nodes[1]
    sets = {n: load_fixed(cluster, n, args.fixed_dir)[: args.per_length] for n in args.lengths}
    kv_args = argparse.Namespace(
        source_engine=source.engine, source_agent=source.agent,
        target_engine=target.engine, target_agent=target.agent,
        slot=args.slot, max_tokens=args.max_tokens,
    )
    params = {k: v for k, v in vars(args).items() if k != "func"}
    summaries = []

    with experiment_run(cluster, "e6", params, args.tag) as r:
        for length, items in sets.items():
            measured = []

            for item in items:
                for rep in range(args.repeat):
                    fields = {"prompt_tokens": length, "prompt_id": item["id"], "rep": rep,
                              "source": source.id, "target_node": target.id,
                              "stitched": item.get("stitched", False),
                              "step": f"{length}/{item['id']}/r{rep}"}
                    step(r, **fields)

                    try:
                        m = kvbench.run_once(item["text"], source.id, kv_args)
                    except SystemExit as exc:  # kvbench exits on HTTP errors
                        r.requests.write({**fields, "status": "error", "error": str(exc)[:300]})
                        logger.warning(f"{fields['step']}: {exc}")
                        continue

                    analysis = kvbench.analyze(m, args.gbps)
                    record = {**fields, "status": "ok", **m,
                              **{k: v for k, v in analysis.items() if k != "links"},
                              "links": {str(g): v for g, v in analysis["links"].items()}}
                    r.requests.write(record)
                    measured.append(m)

            if measured:
                medians = {k: median([m[k] for m in measured]) for k in measured[0]}
                analysis = kvbench.analyze(medians, args.gbps)
                summaries.append(
                    {"prompt_tokens": length, "runs": len(measured), **medians,
                     **{k: v for k, v in analysis.items() if k != "links"},
                     "links": {str(g): v for g, v in analysis["links"].items()}}
                )
                r.write_json("summary.json", summaries)

    return r
