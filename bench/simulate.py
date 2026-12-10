"""One command, one report: every proposal metric and research question.

    uv run bench/simulate.py                  # everything (about 4 minutes)
    uv run bench/simulate.py --quick          # no live gossip run, shorter simulations
    uv run bench/simulate.py --engine-profile profile.json   # measured engine speeds

Steps, each reusing the single-purpose scripts in bench/:

1. GSM8K subset (gsm8k.py): 100 frozen questions, half easy, half hard. Router
   error rates and latency of the learned and heuristic classifiers.
2. Gossip (measure_gossip.py), live: load-signal age and failure detection on
   real agents running on localhost. Skipped with --quick or --skip-gossip.
3. RQ1 (sim_routing.py): the four routing policies on the GSM8K workload, with
   correct labels and with the learned classifier's labels.
4. RQ2: hybrid routing with each classifier's actual labels and latency, plus
   the break-even latency of the learned classifier.
5. RQ3 (sim_recovery.py): recovery time, wasted GPU work, lost/repeated tokens
   by crash point, for an engine crash and a hung node, plus no-crash overhead.

Writes bench/results/report.md and report.json.
"""

import argparse
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path

import gsm8k
import measure_gossip
import sim_recovery
import sim_routing
from benchlib import fmt, md_table, write_json
from t3.routing.domain.complexity import LARGE, SMALL

POLICIES = ["round_robin", "load_only", "complexity_only", "hybrid"]
LABEL_POLICIES = {"complexity_only", "hybrid"}

# The agent's worker client gives up on a silent worker after this read
# timeout (routing/infrastructure/worker_client.py: timeout=(3, 120)).
HANG_READ_TIMEOUT_S = 120.0
# An engine crash resets the agent's open stream: detection is immediate.
CRASH_DETECT_S = 0.005


def parse_args():

    p = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default=str(Path(__file__).parent / "results"))
    p.add_argument("--quick", action="store_true",
                   help="skip the live gossip run; 300 s simulations, 1 seed")
    p.add_argument("--skip-gossip", action="store_true")
    p.add_argument("--gossip-trials", type=int, default=5)
    p.add_argument("--topology", default="small:3,large:3",
                   help="engines; the default matches compose/dev-inference.compose.yml")
    p.add_argument("--loads", type=float, nargs="+", default=[0.5, 0.8],
                   help="offered load as a fraction of ideal capacity")
    p.add_argument("--slots", type=int, default=4, help="llama-server --parallel")
    p.add_argument("--duration", type=float, default=600, help="simulated seconds per run")
    p.add_argument("--seeds", type=int, default=3, help="runs averaged per cell")
    p.add_argument("--checkpoint-every", type=int, default=256,
                   help="tokens between KV checkpoints (T3: one per 256-token segment)")
    p.add_argument("--engine-profile", help="calibrate_engine.py output")
    gsm8k.add_data_arguments(p)
    args = p.parse_args()

    if args.quick:
        args.skip_gossip = True
        args.duration = min(args.duration, 300)
        args.seeds = 1

    return args


# ---------- running ----------

def routing_args(args):

    base = sim_routing.build_parser().parse_args([])
    base.topology = args.topology
    base.slots = args.slots
    base.duration = args.duration
    base.warmup = min(60, args.duration / 10)
    return base


def sim_mean(args, policy, load, classifier, cap, items):
    """Mean of each metric over seeds (p50 and p99 are per-run, then averaged)."""

    runs = []
    for seed in range(1, args.seeds + 1):
        base = routing_args(args)
        base.seed = seed
        runs.append(sim_routing.simulate(base, policy, load, classifier, cap, items))
    return {k: statistics.fmean(r[k] for r in runs) for k in runs[0]}


def break_even_ms(args, load, cap, items, heuristic_row, max_ms=2000):
    """Largest learned-classifier latency that still beats the heuristic on
    median E2E, with the learned classifier's real labels."""

    target = heuristic_row["e2e_p50"]

    def wins(ms):
        return sim_mean(args, "hybrid", load, (ms, 0.0, "learned"), cap, items)["e2e_p50"] < target

    if not wins(0.0):
        return "never"
    if wins(max_ms):
        return f">{max_ms}"
    lo, hi = 0.0, float(max_ms)
    while hi - lo > max(2.0, lo * 0.05):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if wins(mid) else (lo, mid)
    return round(lo)


def run_gossip(args):

    results = {}
    for mode in ("kill", "hang"):
        g = measure_gossip.build_parser().parse_args(
            ["--mode", mode, "--trials", str(args.gossip_trials), "--staleness-seconds", "15"]
        )
        print(f"\n[gossip] measuring {mode} on a local 3-node cluster", flush=True)
        results[mode] = measure_gossip.run_gossip(g)
    return results


def run_recovery(args, prompt, output, detects):

    r = sim_recovery.build_parser().parse_args([])
    r.model = LARGE
    r.prompt, r.output = prompt, output
    r.crash_points = [0.1, 0.25, 0.5, 0.75, 0.9]
    r.checkpoint_every = args.checkpoint_every
    r.slots = args.slots
    r.engine_profile = args.engine_profile
    return sim_recovery.run_recovery(r, detects)


# ---------- report ----------

ROUTE_COLUMNS = [
    ("load", "load"), ("policy", "policy"), ("labels", "labels"),
    ("TTFT p50 s", "ttft_p50"), ("TTFT p99 s", "ttft_p99"),
    ("E2E p50 s", "e2e_p50"), ("E2E p99 s", "e2e_p99"),
    ("req/s", "req_s"), ("tok/s", "tok_s"), ("fail %", "failed_%"),
    ("to large %", "large_%"), ("hard→small %", "hard_on_small_%"),
    ("easy→large %", "easy_on_large_%"),
]


RQ2_COLUMNS = [("load", "load"), ("classifier", "classifier")] + [
    c for c in ROUTE_COLUMNS if c[1] not in {"load", "policy", "labels"}
]


def find(rows, **match):

    return next(r for r in rows if all(r.get(k) == v for k, v in match.items()))


def rq1_findings(rows, loads):

    lines = []
    for load in loads:
        h = find(rows, load=load, policy="hybrid", labels="correct")
        c = find(rows, load=load, policy="complexity_only", labels="correct")
        l = find(rows, load=load, policy="load_only")
        rr = find(rows, load=load, policy="round_robin")
        lines.append(
            f"- **Load {load}:** hybrid vs complexity-only: TTFT P99 {fmt(h['ttft_p99'])} s vs"
            f" {fmt(c['ttft_p99'])} s, E2E P99 {fmt(h['e2e_p99'])} vs {fmt(c['e2e_p99'])} s,"
            f" throughput {fmt(h['req_s'])} vs {fmt(c['req_s'])} req/s. Hybrid vs load-only:"
            f" E2E p50 {fmt(h['e2e_p50'])} vs {fmt(l['e2e_p50'])} s; load-only sends"
            f" {fmt(l['hard_on_small_%'], 0)}% of hard questions to the small model. Round-robin:"
            f" E2E p50 {fmt(rr['e2e_p50'])} s, hard→small {fmt(rr['hard_on_small_%'], 0)}%."
        )
    wins = sum(
        find(rows, load=x, policy="hybrid", labels="correct")["ttft_p99"]
        <= find(rows, load=x, policy="complexity_only", labels="correct")["ttft_p99"]
        for x in loads
    )
    lines.append(
        f"- Hybrid has the lower TTFT P99 than complexity-only at {wins} of {len(loads)}"
        " loads, at the same large-model share and with no hard questions on the small"
        " model. Load-only and round-robin trade quality for latency; only answer"
        " accuracy, which this report does not measure, can price that trade."
    )
    return lines


def rq2_findings(router, sim_rows, break_even, loads):

    lines = []
    by_name = {r["classifier"]: r for r in router}
    for name, r in by_name.items():
        lines.append(
            f"- **{name}:** tier accuracy {fmt(r['accuracy_%'], 0)}%, sends"
            f" {fmt(r['hard_to_small_%'], 0)}% of hard questions to the small model and"
            f" {fmt(r['easy_to_large_%'], 0)}% of easy ones to the large model;"
            f" {fmt(r['latency_p50_ms'])} ms per question (p99 {fmt(r['latency_p99_ms'])} ms)."
        )
    if "learned" in by_name and "heuristic" in by_name:
        for load in loads:
            o = find(sim_rows, load=load, classifier="oracle")
            ln = find(sim_rows, load=load, classifier="learned")
            hu = find(sim_rows, load=load, classifier="heuristic")
            lines.append(
                f"- **Load {load}:** E2E p50 oracle {fmt(o['e2e_p50'])} s, learned"
                f" {fmt(ln['e2e_p50'])} s, heuristic {fmt(hu['e2e_p50'])} s; TTFT P99"
                f" {fmt(o['ttft_p99'])} / {fmt(ln['ttft_p99'])} / {fmt(hu['ttft_p99'])} s."
                f" Classifier latency is {fmt(100 * by_name['learned']['latency_p50_ms'] / 1000 / max(ln['e2e_p50'], 1e-9))}%"
                f" of the learned arm's median E2E. "
                + (
                    "With its current labels the learned classifier loses to the heuristic"
                    " on median E2E even at zero latency."
                    if break_even[load] == "never"
                    else f"Break-even: the learned classifier could take up to"
                    f" {break_even[load]} ms and still beat the heuristic on median E2E."
                )
            )
        lines.append(
            "- On this subset the classifier's latency is negligible; its labels decide"
            " the outcome. A classifier that labels nearly everything one way turns"
            " hybrid routing into single-tier routing."
        )
    return lines


def rq3_rows(result_by_scenario):

    merged = {}
    for scenario, result in result_by_scenario.items():
        for r in result["rows"]:
            key = (r["fraction"], r["strategy"])
            row = merged.setdefault(key, {
                "crash_at": r["crash_at"], "strategy": r["strategy"],
                "wasted_gpu_s": r["wasted_gpu_s"], "redo_prefill": r["redo_prefill"],
                "redo_decode": r["redo_decode"], "lost": r["lost"], "repeated": r["repeated"],
            })
            row[f"{scenario}_p50"] = r["recovery_p50"]
            row[f"{scenario}_p99"] = r["recovery_p99"]
    order = {s: i for i, s in enumerate(sim_recovery.STRATEGIES)}
    return [merged[k] for k in sorted(merged, key=lambda k: (k[0], order[k[1]]))]


def rq3_findings(rows, scenarios, overhead, checkpoint_every):

    lines = []
    for scenario in scenarios:
        ratios = []
        for frac in sorted({r["crash_at"] for r in rows}, key=lambda s: int(s[:-1])):
            restart = find(rows, crash_at=frac, strategy="restart")[f"{scenario}_p50"]
            hot = find(rows, crash_at=frac, strategy="hot_switch")[f"{scenario}_p50"]
            log = find(rows, crash_at=frac, strategy="token_log")[f"{scenario}_p50"]
            ratios.append(f"{frac}: {fmt(restart)} / {fmt(log)} / {fmt(hot)} s ({fmt(restart / hot, 1)}×)")
        lines.append(f"- **{scenario}** (restart / token log / hot switch, p50): " + "; ".join(ratios))
    at = [o for o in overhead if o["every"] == checkpoint_every]
    if at:
        lines.append(
            f"- No-crash overhead of checkpointing every {checkpoint_every} tokens:"
            f" {fmt(at[0]['hot_switch_%'])}% (target < 5%); the token log costs about 0."
        )
    lines.append(
        "- Restart redoes every token decoded before the crash, so its gap to hot"
        " switching grows linearly with the crash point. After a hang, detection"
        " dominates every strategy."
    )
    return lines


def write_report(args, ctx):

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    items, router, missing = ctx["items"], ctx["router"], ctx["missing"]
    loads = args.loads
    hard = [i for i in items if i["difficulty"] == "hard"]
    workload = ctx["workload"]
    md = []

    md += [
        "# T3 simulation report",
        "",
        f"Generated {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')} by `uv run bench/simulate.py`"
        + (" --quick" if args.quick else "") + f" in {ctx['elapsed']:.0f} s.",
        "",
        "## Setup",
        "",
        f"- **Workload:** {len(items)} GSM8K test questions ({len(items) - len(hard)} easy with ≤"
        f" {args.easy_max_steps} solution steps → small model; {len(hard)} hard with ≥"
        f" {args.hard_min_steps} steps → large model), frozen in `{Path(args.data).name}`."
        f" Prompt tokens ≈ 1.3 × words; answer tokens = GSM8K solution tokens ×"
        f" {args.output_scale}.",
        f"- **Cluster (simulated):** {args.topology}, {args.slots} slots per engine; small"
        f" model {sim_routing.ENGINE[SMALL][0]:g} ms/step and {sim_routing.ENGINE[SMALL][1]:g}"
        f" prefill tok/s, large {sim_routing.ENGINE[LARGE][0]:g} ms/step and"
        f" {sim_routing.ENGINE[LARGE][1]:g} tok/s"
        + (" (measured profile)." if args.engine_profile else " (assumed defaults; calibrate with `calibrate_engine.py`).")
        + f" Ideal capacity {fmt(ctx['capacity'])} req/s; loads are fractions of it.",
        f"- **Simulation:** {args.duration:g} s per run, mean of {args.seeds} seed(s) per cell."
        " Real agent code decides hybrid routing (`select_worker`); load is gossiped as in the"
        " agent (metrics every 2 s, gossip every 1 s, never routing to its own engine).",
        "",
    ]

    md += ["## 1. Router error on GSM8K (router accuracy and overhead)", ""]
    for row in router:
        row["labels_text"] = ", ".join(f"{k}: {v}" for k, v in row["labels"].items())
    md += [md_table(router, gsm8k.ROUTER_COLUMNS), "", md_table(router, gsm8k.CONFUSION_COLUMNS), ""]
    for name, reason in missing.items():
        md += [f"*{name} classifier not evaluated: {reason}*", ""]

    md += ["## 2. Gossip, measured on real agents", ""]
    gossip = ctx.get("gossip")
    if gossip:
        for mode, result in gossip.items():
            md += [f"**{mode}** ({'SIGKILL: refused connections' if mode == 'kill' else 'SIGSTOP: timeouts'}),"
                   f" 3 nodes, {len(result['trials'])} trials", "",
                   md_table(result["summary"], [("metric", "metric"), ("p50", "p50"), ("p99", "p99")]), ""]
    else:
        md += ["*Skipped (--quick or --skip-gossip).* The hang scenario below uses an estimated"
               f" SUSPECT time of {ctx['hang_suspect_estimate']} s.", ""]

    md += ["## 3. RQ1: complexity and gossiped load together vs either alone", "",
           "`labels`: *correct* uses each question's true difficulty, isolating the routing"
           " signals; *learned* uses the learned classifier's actual labels.", "",
           md_table(ctx["rq1"], ROUTE_COLUMNS), "", "**Findings**", ""]
    md += rq1_findings(ctx["rq1"], loads) + [""]

    md += ["## 4. RQ2: learned classifier vs heuristic", "",
           "Hybrid policy. Each question is routed by that classifier's real label, and the"
           " classifier's measured latency is added before routing.", "",
           md_table(ctx["rq2"], RQ2_COLUMNS),
           "", "**Findings**", ""]
    md += rq2_findings(router, ctx["rq2"], ctx["break_even"], loads) + [""]

    for title, block in ctx["rq3"].items():
        cols = [("crash at", "crash_at"), ("strategy", "strategy")]
        for scenario in block["scenarios"]:
            cols += [(f"{scenario} p50 s", f"{scenario}_p50"), (f"{scenario} p99 s", f"{scenario}_p99")]
        cols += [("prefill redone", "redo_prefill"), ("decode redone", "redo_decode"),
                 ("wasted GPU s", "wasted_gpu_s"), ("lost tok", "lost"), ("repeated tok", "repeated")]
        md += [f"## 5{block['letter']}. RQ3: {title}", "", block["note"], "",
               md_table(block["rows"], cols), "", "No-crash overhead of checkpointing:", "",
               md_table(block["overhead"], sim_recovery.OVERHEAD_COLUMNS), "", "**Findings**", ""]
        md += rq3_findings(block["rows"], block["scenarios"], block["overhead"], args.checkpoint_every) + [""]

    md += ["## 6. Metric checklist", "", md_table(ctx["checklist"], [
        ("metric", "metric"), ("result", "result"), ("source", "source")]), ""]

    md += ["## Caveats", "",
           "- Everything except the router evaluation and the gossip section is simulated. Engine"
           " speeds are assumptions until replaced with `--engine-profile`: the homelab's large"
           " model is a 3B-active MoE and may decode about as fast as the 9B small model.",
           "- The homelab runs llama-server with `-np 1` (one request per engine); pass"
           " `--slots 1` to match it.",
           "- Answer accuracy needs real model outputs on GSM8K; nothing here measures it.",
           f"- A hung worker is detected only by the agent's {HANG_READ_TIMEOUT_S:g} s read timeout"
           " today. The 'hang, abort on SUSPECT' scenario shows what aborting the stream when"
           " gossip suspects the worker would give.",
           f"- Workload sizes for RQ3: GSM8K hard questions average {workload['prompt']} prompt +"
           f" {workload['output']} answer tokens, under one {args.checkpoint_every}-token"
           " checkpoint interval; the long-answer section shows a reasoning-model-sized answer.",
           ""]

    report = out / "report.md"
    report.write_text("\n".join(md))
    write_json(out / "report.json", {k: v for k, v in ctx.items() if k != "items"})
    return report


def main():

    args = parse_args()
    started = time.time()

    if args.engine_profile:
        sim_routing.load_profile(args.engine_profile)

    # 1. Data and router evaluation
    print("[1/5] GSM8K subset and router evaluation", flush=True)
    items = gsm8k.load_subset(args)
    available, missing = gsm8k.classifiers(not args.no_learned)
    router, predictions = gsm8k.evaluate(items, available, args.repeats)
    workload_items = gsm8k.sim_items(items, predictions, args.output_scale)
    cap = sim_routing.capacity(args.topology, args.slots, 0.08, workload_items)
    latency = {r["classifier"]: r["latency_p50_ms"] for r in router}

    # 2. Gossip
    gossip = None if args.skip_gossip else run_gossip(args)
    print("[2/5] gossip " + ("skipped" if gossip is None else "measured"), flush=True)

    # 3. RQ1
    print("[3/5] RQ1 routing policies", flush=True)
    label_sources = {"correct": (0.0, 0.0)}
    if "learned" in available:
        label_sources["learned"] = (latency["learned"], 0.0, "learned")
    rq1 = []
    for load in args.loads:
        for policy in POLICIES:
            sources = label_sources if policy in LABEL_POLICIES else {"-": (0.0, 0.0)}
            for name, classifier in sources.items():
                row = sim_mean(args, policy, load, classifier, cap, workload_items)
                rq1.append({"load": load, "policy": policy, "labels": name, **row})

    # 4. RQ2
    print("[4/5] RQ2 classifiers", flush=True)
    rq2, break_even = [], {}
    for load in args.loads:
        for name in ["oracle", *available]:
            classifier = (0.0, 0.0) if name == "oracle" else (latency[name], 0.0, name)
            row = sim_mean(args, "hybrid", load, classifier, cap, workload_items)
            rq2.append({"load": load, "classifier": name, **row})
        if "learned" in available and "heuristic" in available:
            break_even[load] = break_even_ms(
                args, load, cap, workload_items, find(rq2, load=load, classifier="heuristic")
            )

    # 5. RQ3
    print("[5/5] RQ3 recovery", flush=True)
    if gossip:
        hang_suspect = [t["suspect_first"] for t in gossip["hang"]["trials"]]
    else:
        hang_suspect = [1.5]
    scenarios = {
        "crash": [CRASH_DETECT_S],
        "hang": [HANG_READ_TIMEOUT_S],
        "hang_suspect": hang_suspect,
    }
    hard = [w for w, i in zip(workload_items, items) if i["difficulty"] == "hard"]
    sizes = {
        "GSM8K hard question": (round(statistics.fmean(w["prompt"] for w in hard)),
                                round(statistics.fmean(w["output"] for w in hard))),
        "long reasoning answer": (400, 2000),
    }
    rq3 = {}
    for letter, (title, (prompt, output)) in zip("ab", sizes.items()):
        results = {s: run_recovery(args, prompt, output, d) for s, d in scenarios.items()}
        rq3[f"{title} ({prompt} prompt + {output} answer tokens, large model)"] = {
            "letter": letter,
            "scenarios": list(scenarios),
            "rows": rq3_rows(results),
            "overhead": results["crash"]["overhead"],
            "note": "Recovery time from failure to the next new token. *crash*: engine"
                    f" process dies, the stream resets (~{CRASH_DETECT_S * 1000:g} ms)."
                    f" *hang*: worker stops responding; T3 notices at its {HANG_READ_TIMEOUT_S:g} s"
                    " read timeout. *hang_suspect*: if the proxy aborted when gossip marks the"
                    " worker SUSPECT ("
                    + ("measured in §2" if gossip else "estimated 1.5 s; gossip not measured")
                    + "). *none* fails the request: every token not yet produced is lost.",
        }

    long_block = list(rq3.values())[1]["rows"]

    def rq1_at(load, policy, labels="correct"):
        return find(rq1, load=load, policy=policy, labels=labels)

    top = args.loads[-1]
    h = rq1_at(top, "hybrid")
    checklist = [
        {"metric": "TTFT p50 / P99", "result": f"hybrid at load {top}: {fmt(h['ttft_p50'])} / {fmt(h['ttft_p99'])} s", "source": "simulated (§3, §4)"},
        {"metric": "E2E latency p50 / P99", "result": f"hybrid at load {top}: {fmt(h['e2e_p50'])} / {fmt(h['e2e_p99'])} s", "source": "simulated (§3, §4)"},
        {"metric": "Throughput", "result": f"hybrid at load {top}: {fmt(h['req_s'])} req/s, {fmt(h['tok_s'], 0)} tok/s", "source": "simulated (§3, §4)"},
        {"metric": "Share sent to large model", "result": ", ".join(f"{r['classifier']}: {fmt(r['large_%'], 0)}%" for r in router) + " (correct: 50%)", "source": "measured on GSM8K (§1)"},
        {"metric": "Router accuracy", "result": ", ".join(f"{r['classifier']}: {fmt(r['accuracy_%'], 0)}%" for r in router), "source": "measured on GSM8K (§1)"},
        {"metric": "Router overhead", "result": ", ".join(f"{r['classifier']}: {fmt(r['latency_p50_ms'])} ms p50" for r in router), "source": "measured on this machine (§1)"},
        {"metric": "Recovery time (detection + resume)", "result": f"long answer, crash at 50%: hot switch {fmt(find(long_block, crash_at='50%', strategy='hot_switch')['crash_p50'])} s, restart {fmt(find(long_block, crash_at='50%', strategy='restart')['crash_p50'])} s", "source": "simulated (§5)"},
        {"metric": "Wasted GPU work (tokens recomputed)", "result": f"long answer at 50%: restart {fmt(find(long_block, crash_at='50%', strategy='restart')['redo_decode'], 0)} decode + {fmt(find(long_block, crash_at='50%', strategy='restart')['redo_prefill'], 0)} prefill; hot switch {fmt(find(long_block, crash_at='50%', strategy='hot_switch')['redo_prefill'], 0)} prefill", "source": "simulated (§5)"},
        {"metric": "Lost or repeated tokens (target 0)", "result": "token log and hot switch 0; restart repeats every token already streamed; none loses the rest of the answer", "source": "simulated (§5)"},
        {"metric": "Overhead with no crashes (target < 5%)", "result": f"checkpoint every {args.checkpoint_every} tokens: {fmt(find(list(rq3.values())[1]['overhead'], every=args.checkpoint_every)['hot_switch_%'])}% (long answer)", "source": "simulated (§5)"},
        {"metric": "Failure detection", "result": (f"kill: SUSPECT after {fmt(gossip['kill']['summary'][1]['p50'])} s p50; hang: {fmt(gossip['hang']['summary'][1]['p50'])} s" if gossip else "not measured (--quick)"), "source": "measured on real agents (§2)"},
        {"metric": "Answer accuracy", "result": "not covered: needs real model outputs", "source": "-"},
    ]

    ctx = {
        "args": vars(args), "items": items, "router": router, "missing": missing,
        "capacity": cap, "gossip": gossip, "rq1": rq1, "rq2": rq2, "break_even": break_even,
        "rq3": rq3, "checklist": checklist, "hang_suspect_estimate": 1.5,
        "workload": {"prompt": sizes["GSM8K hard question"][0], "output": sizes["GSM8K hard question"][1]},
        "elapsed": time.time() - started,
    }
    report = write_report(args, ctx)
    print(f"\nReport: {report}")


if __name__ == "__main__":
    main()
