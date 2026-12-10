"""bench: benchmark a running T3 cluster.

    bench workload pool  --hf-dataset NAME | --from-file PATH   real prompts, frozen
    bench workload fixed --lengths 256 1024 ...                 cut to exact token counts
    bench e1 ... e6                                             run one experiment
    bench report RUN_DIR...                                     figures and tables

Every command reads the cluster from --config (default bench.toml).
"""

import argparse
import logging
import os
import sys
from pathlib import Path

from t3.benchmarking.config import load_cluster
from t3.benchmarking.experiments import (
    e1_engine,
    e2_overhead,
    e3_load,
    e4_detection,
    e5_failure_load,
    e6_checkpoint,
)

EXPERIMENTS = {
    "e1": (e1_engine, "engine baseline: latency vs concurrency and prompt length"),
    "e2": (e2_overhead, "T3 overhead: gateway path vs direct, same prompt and engine"),
    "e3": (e3_load, "serving under load: open-loop rate sweep, T3 or round-robin baseline"),
    "e4": (e4_detection, "failure detection: kill and restart nodes, time to suspect/dead/rejoin"),
    "e5": (e5_failure_load, "failure under load: kill a node mid-run"),
    "e6": (e6_checkpoint, "checkpoint restore vs recompute, by prompt length"),
}


def workload_pool(cluster, args):

    from t3.benchmarking.workload import build_pool, write_jsonl

    engine = args.engine or (cluster.nodes[0].engine if cluster and args.count_tokens else None)
    pool = build_pool(hf_dataset=args.hf_dataset, hf_config=args.hf_config, split=args.split,
                      from_file=args.from_file, field=args.field, limit=args.limit,
                      engine=engine if args.count_tokens else None, min_chars=args.min_chars)
    out = args.out or Path(cluster.results_dir if cluster else "results") / "workload" / "pool.jsonl"
    write_jsonl(out, pool)

    counted = [p["tokens"] for p in pool if p["tokens"] is not None]
    print(f"{len(pool)} prompts -> {out}")
    if counted:
        counted.sort()
        print(f"tokens: median {counted[len(counted) // 2]}, max {counted[-1]}")


def workload_fixed(cluster, args):

    from t3.benchmarking.workload import fixed_length_set, load_items, write_jsonl

    root = Path(cluster.results_dir if cluster else "results") / "workload"
    pool = load_items(args.pool or root / "pool.jsonl")
    engine = args.engine or cluster.nodes[0].engine
    out_dir = Path(args.out_dir or root)

    for n in args.lengths:
        rows = fixed_length_set(pool, engine, n, args.count, seed=args.seed)
        path = write_jsonl(out_dir / f"fixed-{n}.jsonl", rows)
        stitched = sum(r["stitched"] for r in rows)
        off = [r["tokens"] - n for r in rows if r["tokens"] != n]
        print(f"{n} tokens: {len(rows)} prompts ({stitched} stitched) -> {path}"
              + (f"; {len(off)} re-tokenize off by up to {max(map(abs, off))}" if off else ""))


def parser():

    p = argparse.ArgumentParser(prog="bench", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", default=os.getenv("BENCH_CONFIG", "bench.toml"))
    p.add_argument("--log-level", default=os.getenv("LOG_LEVEL", "INFO"))
    sub = p.add_subparsers(dest="command", required=True)

    w = sub.add_parser("workload", help="build the prompt workload")
    wsub = w.add_subparsers(dest="workload_command", required=True)

    pool = wsub.add_parser("pool", help="real prompts from a dataset, deduplicated")
    source = pool.add_mutually_exclusive_group(required=True)
    source.add_argument("--hf-dataset")
    source.add_argument("--from-file", help=".jsonl/.json/.csv/.parquet, else one prompt per line")
    pool.add_argument("--hf-config")
    pool.add_argument("--split", default="train")
    pool.add_argument("--field", help="prompt column (default: guessed)")
    pool.add_argument("--limit", type=int, default=5000, help="dataset rows to read")
    pool.add_argument("--min-chars", type=int, default=20)
    pool.add_argument("--count-tokens", action="store_true",
                      help="count tokens with an engine's tokenizer (needs llama-server)")
    pool.add_argument("--engine", help="engine URL for --count-tokens (default: first node)")
    pool.add_argument("--out")
    pool.set_defaults(func=workload_pool)

    fixed = wsub.add_parser("fixed", help="cut real prompts to exact token lengths")
    fixed.add_argument("--lengths", nargs="+", type=int, required=True)
    fixed.add_argument("--count", type=int, default=50, help="prompts per length")
    fixed.add_argument("--pool")
    fixed.add_argument("--engine", help="engine whose tokenizer to use (default: first node)")
    fixed.add_argument("--out-dir")
    fixed.add_argument("--seed", type=int, default=0)
    fixed.set_defaults(func=workload_fixed)

    for name, (module, help_text) in EXPERIMENTS.items():
        e = sub.add_parser(name, help=help_text, description=module.__doc__,
                           formatter_class=argparse.RawDescriptionHelpFormatter)
        e.add_argument("--tag", help="label for the run directory and the report")
        module.add_arguments(e)
        e.set_defaults(func=module.run)

    r = sub.add_parser("report", help="figures and tables from finished runs")
    r.add_argument("runs", nargs="+", help="run directories")
    r.add_argument("--out", default="results/report")
    r.set_defaults(func=None)

    return p


def main(argv=None):

    args = parser().parse_args(argv)
    logging.basicConfig(level=args.log_level.upper(),
                        format="%(asctime)s %(levelname)-7s %(name)s %(message)s")
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    if args.command == "report":
        from t3.benchmarking.report import build

        print(build(args.runs, args.out))
        return

    cluster = load_cluster(args.config) if Path(args.config).exists() else None

    if cluster is None and not (args.command == "workload" and args.workload_command == "pool"):
        sys.exit(f"No cluster config at {args.config}; copy bench.example.toml")

    args.func(cluster, args)


if __name__ == "__main__":
    main()
