"""Router error rates on a 100-question GSM8K subset of easy and hard
questions, and what those errors do to a simulated cluster.

1. Data: downloads GSM8K (openai/gsm8k, "main", test split) once, picks easy
   and hard questions by the number of steps in the reference solution, and
   freezes the subset to bench/data/gsm8k_subset.jsonl so every run uses the
   same questions. Easy questions should go to the small model and hard ones
   to the large model.
2. Router evaluation: runs each classifier the agent could use on every
   question. The learned classifier is the agent's real one
   (t3.routing.infrastructure.complexity_classifier; `uv sync --extra routing`).
   The heuristic is sim_classifier.heuristic_label. Reports tier accuracy,
   the two kinds of misrouting, the confusion matrix and latency.
3. With --simulate: replays the subset through sim_routing.py's cluster under
   the hybrid policy, once per classifier, each request routed by that
   classifier's actual label for that question.

    uv run bench/gsm8k.py
    uv run bench/gsm8k.py --simulate
    uv run bench/gsm8k.py --refresh --n 200 --hard-share 0.3
"""

import argparse
import json
import random
import statistics
import time
from pathlib import Path

from benchlib import p50, p99, print_table, write_json
from t3.routing.domain.complexity import LARGE, SMALL, required_model_type

DATA = Path(__file__).parent / "data" / "gsm8k_subset.jsonl"

# Ground truth: which model size each difficulty should go to
TRUE_LABEL = {"easy": "SIMPLE", "hard": "COMPLEX"}


def solution_steps(answer):
    """GSM8K solutions put one reasoning step per line, then '#### <answer>'."""

    body = answer.split("####")[0]
    return len([line for line in body.strip().splitlines() if line.strip()])


def approx_tokens(text):

    # About 1.3 tokens per English word for Llama/Qwen-style tokenizers
    return max(1, round(len(text.split()) * 1.3))


def select_subset(rows, n, hard_share, easy_max_steps, hard_min_steps, seed):

    easy, hard = [], []
    for index, row in enumerate(rows):
        steps = solution_steps(row["answer"])
        item = {
            "id": f"gsm8k-test-{index}",
            "question": row["question"],
            "final_answer": row["answer"].split("####")[-1].strip(),
            "steps": steps,
            "solution_tokens": approx_tokens(row["answer"].split("####")[0]),
            "prompt_tokens": approx_tokens(row["question"]),
        }
        if steps <= easy_max_steps:
            easy.append({**item, "difficulty": "easy"})
        elif steps >= hard_min_steps:
            hard.append({**item, "difficulty": "hard"})

    n_hard = round(n * hard_share)
    n_easy = n - n_hard
    if n_easy > len(easy) or n_hard > len(hard):
        raise SystemExit(
            f"Asked for {n_easy} easy / {n_hard} hard, have {len(easy)} / {len(hard)};"
            " loosen --easy-max-steps or --hard-min-steps"
        )

    rng = random.Random(seed)
    subset = rng.sample(easy, n_easy) + rng.sample(hard, n_hard)
    rng.shuffle(subset)

    for item in subset:
        item["true_label"] = TRUE_LABEL[item["difficulty"]]

    return subset


def load_subset(args):
    """The frozen subset; downloads and builds it on first use or --refresh."""

    path = Path(args.data)
    meta_path = path.with_suffix(".meta.json")
    params = {"n": args.n, "hard_share": args.hard_share, "easy_max_steps": args.easy_max_steps,
              "hard_min_steps": args.hard_min_steps, "seed": args.data_seed,
              "source": "openai/gsm8k main test"}

    if path.exists() and not args.refresh:
        meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
        if meta.get("params", params) != params:
            print(f"Note: {path} was built with {meta['params']}; pass --refresh to rebuild")
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    from datasets import load_dataset

    print("Downloading GSM8K (openai/gsm8k, main, test)...", flush=True)
    rows = load_dataset("openai/gsm8k", "main", split="test")
    subset = select_subset(rows, args.n, args.hard_share, args.easy_max_steps,
                           args.hard_min_steps, args.data_seed)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(item) + "\n" for item in subset))
    meta_path.write_text(json.dumps({"params": params, "from_rows": len(rows)}, indent=2) + "\n")
    print(f"Wrote {len(subset)} questions to {path}")

    return subset


def classifiers(include_learned=True):
    """{name: classify(text) -> label}, and {name: why unavailable}."""

    from sim_classifier import heuristic_label

    available = {"heuristic": heuristic_label}
    missing = {}

    if include_learned:
        try:
            from t3.routing.infrastructure.complexity_classifier import (
                classify_query,
                load_classifier,
            )

            load_classifier()
            available["learned"] = classify_query
        except ImportError as exc:
            missing["learned"] = f"{exc}; run `uv sync --extra routing --extra bench`"
        except (OSError, ValueError) as exc:
            missing["learned"] = f"could not load the model: {exc}"

    return available, missing


def evaluate(items, available, repeats=3):
    """Per-classifier error rates and latency, and each item's predicted label."""

    predictions = {item["id"]: {} for item in items}
    rows = []

    for name, classify in available.items():
        classify(items[0]["question"])  # warm up
        latencies = []

        for rep in range(repeats):
            for item in items:
                started = time.perf_counter()
                label = classify(item["question"])
                latencies.append((time.perf_counter() - started) * 1000)
                if rep == 0:
                    predictions[item["id"]][name] = str(label).upper()

        rows.append({"classifier": name, **score(items, predictions, name),
                     "latency_p50_ms": p50(latencies), "latency_p99_ms": p99(latencies)})

    return rows, predictions


def score(items, predictions, name):

    def tier(label):
        return required_model_type(label)

    easy = [i for i in items if i["difficulty"] == "easy"]
    hard = [i for i in items if i["difficulty"] == "hard"]
    wrong = [i for i in items if tier(predictions[i["id"]][name]) != tier(i["true_label"])]
    labels = [predictions[i["id"]][name] for i in items]

    return {
        "n": len(items),
        "accuracy_%": 100 * (1 - len(wrong) / len(items)),
        "error_%": 100 * len(wrong) / len(items),
        "hard_to_small_%": 100 * sum(tier(predictions[i["id"]][name]) == SMALL for i in hard) / max(len(hard), 1),
        "easy_to_large_%": 100 * sum(tier(predictions[i["id"]][name]) == LARGE for i in easy) / max(len(easy), 1),
        "large_%": 100 * sum(tier(label) == LARGE for label in labels) / len(labels),
        "easy_small": sum(tier(predictions[i["id"]][name]) == SMALL for i in easy),
        "easy_large": sum(tier(predictions[i["id"]][name]) == LARGE for i in easy),
        "hard_small": sum(tier(predictions[i["id"]][name]) == SMALL for i in hard),
        "hard_large": sum(tier(predictions[i["id"]][name]) == LARGE for i in hard),
        "labels": dict(sorted({l: labels.count(l) for l in set(labels)}.items())),
    }


def sim_items(items, predictions, output_scale):
    """Dataset items in the form sim_routing.Simulation replays."""

    return [
        {
            "label": item["true_label"],
            "prompt": item["prompt_tokens"],
            # A model's worked answer is longer than GSM8K's terse solution
            "output": max(8, round(item["solution_tokens"] * output_scale)),
            "predicted": predictions.get(item["id"], {}),
        }
        for item in items
    ]


ROUTER_COLUMNS = [
    ("classifier", "classifier"), ("n", "n"), ("tier accuracy %", "accuracy_%"),
    ("error %", "error_%"), ("hard→small %", "hard_to_small_%"),
    ("easy→large %", "easy_to_large_%"), ("sent to large %", "large_%"),
    ("latency p50 ms", "latency_p50_ms"), ("latency p99 ms", "latency_p99_ms"),
]

CONFUSION_COLUMNS = [
    ("classifier", "classifier"), ("easy → small", "easy_small"), ("easy → large", "easy_large"),
    ("hard → small", "hard_small"), ("hard → large", "hard_large"), ("labels", "labels_text"),
]


def add_data_arguments(parser):

    parser.add_argument("--data", default=str(DATA), help="frozen subset (JSONL)")
    parser.add_argument("--refresh", action="store_true", help="rebuild the subset")
    parser.add_argument("--n", type=int, default=100, help="questions in the subset")
    parser.add_argument("--hard-share", type=float, default=0.5)
    parser.add_argument("--easy-max-steps", type=int, default=2,
                        help="easy: at most this many solution steps")
    parser.add_argument("--hard-min-steps", type=int, default=5,
                        help="hard: at least this many solution steps")
    parser.add_argument("--data-seed", type=int, default=0)
    parser.add_argument("--output-scale", type=float, default=2.0,
                        help="simulated answer length = GSM8K solution tokens x this")
    parser.add_argument("--no-learned", action="store_true",
                        help="skip the learned classifier (no torch needed)")
    parser.add_argument("--repeats", type=int, default=3, help="latency passes over the subset")


def main():

    from sim_routing import build_parser, capacity, load_profile, simulate

    parser = build_parser()
    parser.description = __doc__.splitlines()[0]
    parser.set_defaults(topology="small:3,large:3", loads=[0.5, 0.8], duration=600)
    add_data_arguments(parser)
    parser.add_argument("--simulate", action="store_true",
                        help="replay the subset through the simulated cluster")
    parser.add_argument("--seeds", type=int, default=3)
    args = parser.parse_args()

    if args.engine_profile:
        load_profile(args.engine_profile)

    items = load_subset(args)
    available, missing = classifiers(not args.no_learned)
    rows, predictions = evaluate(items, available, args.repeats)

    for name, reason in missing.items():
        print(f"\n{name} classifier unavailable: {reason}")

    hard = sum(i["difficulty"] == "hard" for i in items)
    print_table(rows, ROUTER_COLUMNS,
                title=f"Router error on GSM8K: {len(items) - hard} easy + {hard} hard questions")
    for row in rows:
        row["labels_text"] = ", ".join(f"{k}: {v}" for k, v in row["labels"].items())
    print_table(rows, CONFUSION_COLUMNS, title="Confusion (questions)")

    result = {"args": vars(args), "router": rows, "missing": missing, "predictions": predictions}

    if args.simulate:
        workload = sim_items(items, predictions, args.output_scale)
        cap = capacity(args.topology, args.slots, args.batch_penalty, workload)
        latency = {r["classifier"]: r["latency_p50_ms"] for r in rows}
        sim_rows = []

        for load in args.loads:
            for name in ["oracle", *available]:
                classifier = (0.0, 0.0) if name == "oracle" else (latency[name], 0.0, name)
                runs = []
                for seed in range(args.seed, args.seed + args.seeds):
                    sim_args = argparse.Namespace(**{**vars(args), "seed": seed})
                    runs.append(simulate(sim_args, "hybrid", load, classifier, cap, workload))
                row = {k: statistics.fmean(r[k] for r in runs) for k in runs[0]}
                sim_rows.append({"load": load, "classifier": name, **row})

        from sim_routing import COLUMNS

        print_table(sim_rows, [c for c in COLUMNS if c[1] != "policy"],
                    title=f"Hybrid routing of the GSM8K subset, {args.topology},"
                    f" capacity ≈ {cap:.2f} req/s (mean of {args.seeds} seeds)")
        result["simulation"] = sim_rows

    write_json(args.json, result)


if __name__ == "__main__":
    main()
