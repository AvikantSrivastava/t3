"""E2 T3 overhead: what the T3 path adds to one request.

For each prompt: send it through the gateway, see which worker answered, then
send the same request straight to that worker's engine. Both requests start
with that engine's slots erased, so neither benefits from the other's cache.
The direct request mirrors what the agent sends (messages only, no
streaming), so the difference is the T3 path: gateway, readiness check, agent,
classifier and the extra hops. Low load: one pair at a time.

With greedy sampling on the engines (llama-server --temp 0) both answers are
identical, which makes the pairs exact; `same_answer` records whether they were.
"""

from t3.benchmarking.analysis import median, percentile, summarize
from t3.benchmarking.clients import engine_chat, erase_slots, gateway_query
from t3.benchmarking.experiments.common import experiment_run, load_pool, step
from t3.benchmarking.loadgen import Recorder, cycle_items
from t3.benchmarking.results import read_jsonl


def add_arguments(p):

    p.add_argument("--pairs", type=int, default=50)
    p.add_argument("--pool", help="prompt pool (default: results/workload/pool.jsonl)")
    p.add_argument("--max-prompt-tokens", type=int, default=2048,
                   help="skip longer prompts (needs token counts in the pool)")
    p.add_argument("--seed", type=int, default=0)


def run(cluster, args):

    if not cluster.gateway:
        raise SystemExit("E2 needs [cluster] gateway in the config")

    pool = [p for p in load_pool(cluster, args.pool)
            if p.get("tokens") is None or p["tokens"] <= args.max_prompt_tokens]
    engines = {node.id: node for node in cluster.nodes}
    params = {k: v for k, v in vars(args).items() if k != "func"}
    pairs = []

    with experiment_run(cluster, "e2", params, args.tag) as r:
        recorder = Recorder(r)
        items = cycle_items(pool, seed=args.seed)

        for i in range(args.pairs):
            item = next(items)
            fields = {"pair": i, "prompt_id": item["id"], "step": f"pair-{i}"}
            step(r, **fields)

            for node in cluster.nodes:
                erase_slots(node.engine)

            recorder.started()
            via = recorder.finished(
                gateway_query(cluster.gateway, item["text"], record={**fields, "path": "t3"},
                              keep_text=True)
            )

            node = engines.get(via.get("worker"))
            if via["status"] != "ok" or node is None:
                pairs.append({**fields, "gateway_status": via["status"], "worker": via.get("worker")})
                continue

            erase_slots(node.engine)
            recorder.started()
            direct = recorder.finished(
                engine_chat(node.engine, item["text"], target=f"engine:{node.id}", stream=False,
                            record={**fields, "path": "direct", "node": node.id}, keep_text=True)
            )

            pairs.append(
                {
                    **fields,
                    "worker": node.id,
                    "gateway_status": via["status"],
                    "direct_status": direct["status"],
                    "t3_latency_s": via["latency_s"],
                    "direct_latency_s": direct["latency_s"],
                    "overhead_s": (via["latency_s"] - direct["latency_s"])
                    if direct["status"] == "ok" else None,
                    "same_answer": via.get("answer") == direct.get("answer"),
                    "direct_prompt_ms": (direct.get("timings") or {}).get("prompt_ms"),
                    "direct_predicted_ms": (direct.get("timings") or {}).get("predicted_ms"),
                }
            )

        overheads = [p["overhead_s"] for p in pairs if p.get("overhead_s") is not None]
        exact = [p["overhead_s"] for p in pairs if p.get("overhead_s") is not None and p["same_answer"]]
        r.write_json(
            "summary.json",
            {
                "pairs": len(pairs),
                "complete_pairs": len(overheads),
                "identical_answers": len(exact),
                "overhead_p50_s": median(overheads),
                "overhead_p95_s": percentile(overheads, 95),
                "overhead_p50_s_identical_answers": median(exact),
                "t3": summarize([q for q in _read(r) if q.get("path") == "t3"]),
                "direct": summarize([q for q in _read(r) if q.get("path") == "direct"]),
                "pairs_detail": pairs,
            },
        )

    return r


def _read(r):

    return read_jsonl(r.dir / "requests.jsonl")
