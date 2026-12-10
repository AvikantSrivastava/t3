"""Figures and tables from finished runs.

    bench report results/<run-id> [more runs...] --out results/report

Runs are grouped by experiment. Several E3 runs (e.g. T3 and the round-robin
baseline) are drawn on the same axes, labelled by target and tag.
"""

import json
import logging
from collections import defaultdict
from pathlib import Path

from t3.benchmarking.analysis import group_by, median
from t3.benchmarking.results import read_jsonl

logger = logging.getLogger(__name__)


def load_run(path):

    path = Path(path)
    manifest = json.loads((path / "manifest.json").read_text())
    summary_path = path / "summary.json"

    return {
        "dir": path,
        "manifest": manifest,
        "experiment": manifest["experiment"],
        "label": label_of(manifest),
        "summary": json.loads(summary_path.read_text()) if summary_path.exists() else None,
        "requests": read_jsonl(path / "requests.jsonl"),
        "events": read_jsonl(path / "events.jsonl"),
        "membership": read_jsonl(path / "membership.jsonl"),
    }


def label_of(manifest):

    params = manifest.get("params") or {}
    parts = [params.get("target")] if manifest["experiment"] in {"e3", "e5"} else []
    parts.append(manifest.get("tag"))
    return " ".join(p for p in parts if p) or manifest["run_id"]


def plt():

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as pyplot

    pyplot.rcParams.update({"figure.dpi": 130, "axes.grid": True, "grid.alpha": 0.3,
                            "axes.spines.top": False, "axes.spines.right": False})
    return pyplot


def fmt(value, unit="", digits=2):

    if value is None:
        return "–"
    if isinstance(value, float):
        return f"{value:.{digits}f}{unit}"
    return f"{value}{unit}"


def table(headers, rows):

    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


# ---------- E1 ----------

def report_e1(runs, out, pyplot):

    md = ["## E1 Engine baseline"]

    for run in runs:
        rows = run["summary"] or []
        groups = group_by(rows, "node", "prompt_tokens", "concurrency")
        agg = []

        for (node, length, conc), reps in sorted(groups.items()):
            agg.append({
                "node": node, "prompt_tokens": length, "concurrency": conc,
                "ttft_p50_s": median([x["ttft_p50_s"] for x in reps]),
                "ttft_p95_s": median([x["ttft_p95_s"] for x in reps]),
                "tpot_p50_s": median([x["tpot_p50_s"] for x in reps]),
                "latency_p50_s": median([x["latency_p50_s"] for x in reps]),
                "latency_p95_s": median([x["latency_p95_s"] for x in reps]),
                "tokens_per_s": median([x["output_tokens_per_s"] for x in reps]),
            })

        for node, node_rows in group_by(agg, "node").items():
            fig, (a, b) = pyplot.subplots(1, 2, figsize=(11, 4))
            for (length,), pts in sorted(group_by(node_rows, "prompt_tokens").items()):
                pts.sort(key=lambda x: x["concurrency"])
                a.plot([p["tokens_per_s"] for p in pts], [p["latency_p50_s"] for p in pts],
                       marker="o", label=f"{length} tok")
                for p in pts:
                    a.annotate(f"c{p['concurrency']}", (p["tokens_per_s"] or 0, p["latency_p50_s"] or 0),
                               fontsize=7, xytext=(3, 3), textcoords="offset points")
                b.plot([p["concurrency"] for p in pts], [p["ttft_p50_s"] for p in pts],
                       marker="o", label=f"{length} tok")
            a.set(xlabel="output tokens/s (engine)", ylabel="p50 latency (s)",
                  title=f"{node[0]}: latency vs throughput")
            b.set(xlabel="concurrency", ylabel="p50 time to first token (s)", xscale="log", title="TTFT")
            a.legend(fontsize=8)
            name = f"e1-{node[0]}.png"
            fig.tight_layout()
            fig.savefig(out / name)
            pyplot.close(fig)
            md.append(f"![E1 {node[0]}]({name})")

        md.append(table(
            ["node", "prompt tok", "conc", "TTFT p50", "TTFT p95", "TPOT p50", "latency p50", "latency p95", "tok/s"],
            [[x["node"], x["prompt_tokens"], x["concurrency"], fmt(x["ttft_p50_s"], " s"),
              fmt(x["ttft_p95_s"], " s"), fmt(x["tpot_p50_s"] and x["tpot_p50_s"] * 1000, " ms", 1),
              fmt(x["latency_p50_s"], " s"), fmt(x["latency_p95_s"], " s"), fmt(x["tokens_per_s"], "", 1)]
             for x in agg],
        ))

    return md


# ---------- E2 ----------

def report_e2(runs, out, pyplot):

    md = ["## E2 T3 overhead"]

    for run in runs:
        s = run["summary"] or {}
        pairs = [p for p in s.get("pairs_detail", []) if p.get("overhead_s") is not None]
        if not pairs:
            md.append(f"{run['label']}: no complete pairs")
            continue

        fig, (a, b) = pyplot.subplots(1, 2, figsize=(11, 4))
        a.boxplot([[p["direct_latency_s"] for p in pairs], [p["t3_latency_s"] for p in pairs]],
                  tick_labels=["direct to engine", "through T3"])
        a.set(ylabel="end-to-end latency (s)", title="Same prompt, same engine")
        overheads = sorted(p["overhead_s"] * 1000 for p in pairs)
        b.plot(overheads, [i / len(overheads) for i in range(1, len(overheads) + 1)])
        b.set(xlabel="T3 overhead per request (ms)", ylabel="fraction of requests", title="Overhead CDF")
        name = f"e2-{run['dir'].name}.png"
        fig.tight_layout()
        fig.savefig(out / name)
        pyplot.close(fig)

        md.append(f"![E2]({name})")
        md.append(table(
            ["pairs", "identical answers", "overhead p50", "overhead p95", "T3 p50", "direct p50"],
            [[s["complete_pairs"], s["identical_answers"],
              fmt(s["overhead_p50_s"] and s["overhead_p50_s"] * 1000, " ms", 1),
              fmt(s["overhead_p95_s"] and s["overhead_p95_s"] * 1000, " ms", 1),
              fmt(s["t3"]["latency_p50_s"], " s"), fmt(s["direct"]["latency_p50_s"], " s")]],
        ))

    return md


# ---------- E3 ----------

def report_e3(runs, out, pyplot):

    md = ["## E3 Serving under load"]
    fig, axes = pyplot.subplots(1, 3, figsize=(15, 4))

    for run in runs:
        rows = sorted(run["summary"] or [], key=lambda x: x["rate"])
        rates = [x["rate"] for x in rows]
        axes[0].plot(rates, [x["latency_p50_s"] for x in rows], marker="o", label=f"{run['label']} p50")
        axes[0].plot(rates, [x["latency_p95_s"] for x in rows], marker="x", ls="--", label=f"{run['label']} p95")
        axes[1].plot(rates, [x["throughput_rps"] for x in rows], marker="o", label=f"{run['label']} throughput")
        axes[1].plot(rates, [x.get("goodput_rps") for x in rows], marker="x", ls="--", label=f"{run['label']} goodput")
        axes[2].plot(rates, [x["error_rate"] for x in rows], marker="o", label=run["label"])

        md.append(f"**{run['label']}** ({run['dir'].name}), SLO {fmt(rows[0].get('slo_s') if rows else None, ' s')}")
        md.append(table(
            ["rate", "sent", "ok", "errors", "throughput", "goodput", "p50", "p95", "p99", "by worker"],
            [[x["rate"], x["requests"], x["ok"], x["errors"], fmt(x["throughput_rps"], "/s"),
              fmt(x.get("goodput_rps"), "/s"), fmt(x["latency_p50_s"], " s"), fmt(x["latency_p95_s"], " s"),
              fmt(x["latency_p99_s"], " s"), ", ".join(f"{k}: {v}" for k, v in (x.get("by_worker") or {}).items())]
             for x in rows],
        ))

    axes[0].set(xlabel="offered load (req/s)", ylabel="latency (s)", title="Latency", yscale="log")
    axes[1].set(xlabel="offered load (req/s)", ylabel="req/s", title="Throughput and goodput")
    axes[2].set(xlabel="offered load (req/s)", ylabel="error rate", title="Errors")
    for a in axes:
        a.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(out / "e3.png")
    pyplot.close(fig)
    md.insert(1, "![E3](e3.png)")
    return md


# ---------- E4 ----------

def report_e4(runs, out, pyplot):

    md = ["## E4 Failure detection"]

    for run in runs:
        s = run["summary"] or {}
        rows = s.get("detail", [])
        keys = [k for k in ("suspect_s", "dead_s", "rejoin_s", "routable_s")
                if any(r.get(k) is not None for r in rows)]
        if not keys:
            md.append(f"{run['label']}: no detections recorded")
            continue

        fig, ax = pyplot.subplots(figsize=(7, 4))
        ax.boxplot([[r[k] for r in rows if r.get(k) is not None] for k in keys],
                   tick_labels=[k.removesuffix("_s") for k in keys])
        ax.set(ylabel="seconds after kill / restart", title="Time until every peer notices")
        name = f"e4-{run['dir'].name}.png"
        fig.tight_layout()
        fig.savefig(out / name)
        pyplot.close(fig)

        md.append(f"![E4]({name})")
        md.append(table(
            ["measure", "n", "p50", "p95", "max"],
            [[k, s[k]["n"], fmt(s[k]["p50"], " s"), fmt(s[k]["p95"], " s"), fmt(s[k]["max"], " s")]
             for k in keys],
        ))

    return md


# ---------- E5 ----------

def report_e5(runs, out, pyplot):

    md = ["## E5 Failure under load"]

    for run in runs:
        s = run["summary"] or {}
        tl = s.get("timeline") or []
        if not tl:
            continue

        start = min(r["sent_at"] for r in run["requests"] if r.get("sent_at"))
        fig, a = pyplot.subplots(figsize=(11, 4))
        t = [x["t"] for x in tl]
        a.plot(t, [x["latency_p50_s"] for x in tl], label="p50 latency")
        a.plot(t, [x["latency_p95_s"] for x in tl], ls="--", label="p95 latency")
        a.set(xlabel="time (s)", ylabel="latency (s)", title=f"Node failure under load ({run['label']})")
        b = a.twinx()
        b.bar(t, [x["errors"] for x in tl], width=(t[1] - t[0]) * 0.8 if len(t) > 1 else 1,
              alpha=0.3, color="tab:red", label="errors")
        b.set_ylabel("errors per bucket")

        for e in run["events"]:
            if e["kind"] in {"kill", "start"}:
                a.axvline(e["t"] - start, color="black" if e["kind"] == "kill" else "green", ls=":")
                a.annotate(f"{e['kind']} {e.get('node')}", (e["t"] - start, a.get_ylim()[1] * 0.9), fontsize=8)

        kill = next((e for e in run["events"] if e["kind"] == "kill"), None)
        if kill:
            dead = [m["t"] for m in run["membership"] if m["member"] == kill.get("node")
                    and m["status"] == "dead" and m["t"] >= kill["t"]]
            if dead:
                a.axvline(max(dead) - start, color="tab:purple", ls="-.")
                a.annotate("all peers: dead", (max(dead) - start, a.get_ylim()[1] * 0.75), fontsize=8)

        a.legend(loc="upper left", fontsize=8)
        name = f"e5-{run['dir'].name}.png"
        fig.tight_layout()
        fig.savefig(out / name)
        pyplot.close(fig)

        f = s.get("failure") or {}
        md.append(f"![E5]({name})")
        md.append(table(
            ["errors after kill", "first error", "last error", "recovered after", "baseline p50"],
            [[f.get("errors_after_kill"), fmt(f.get("first_error_s"), " s"), fmt(f.get("last_error_s"), " s"),
              fmt(f.get("recovered_s"), " s"), fmt(f.get("baseline_p50_s"), " s")]],
        ))

    return md


# ---------- E6 ----------

def report_e6(runs, out, pyplot):

    md = ["## E6 Checkpoint restore vs. recompute"]

    for run in runs:
        rows = sorted(run["summary"] or [], key=lambda x: x["prompt_tokens"])
        if not rows:
            continue

        n = [x["prompt_tokens"] for x in rows]
        fig, (a, b, c) = pyplot.subplots(1, 3, figsize=(15, 4))
        a.plot(n, [x["cold_prompt_s"] for x in rows], marker="o", label="cold prefill")
        a.plot(n, [x["warm_prompt_s"] for x in rows], marker="o", label="warm prefill (restored)")
        a.plot(n, [x["via_s"] for x in rows], marker="o", label="checkpoint + restore + warm")
        a.set(xlabel="prompt tokens", ylabel="seconds", title="Recompute vs restore")
        a.legend(fontsize=8)
        b.plot(n, [x["end_to_end_speedup"] for x in rows], marker="o", label="end to end")
        b.plot(n, [x["prefill_speedup"] for x in rows], marker="o", label="prefill only")
        b.axhline(1, color="grey", lw=0.8)
        b.set(xlabel="prompt tokens", ylabel="speedup (×)", title="Speedup over recompute")
        b.legend(fontsize=8)
        c.plot(n, [x["blob_mb"] for x in rows], marker="o")
        c.set(xlabel="prompt tokens", ylabel="checkpoint size (MB)", title="Blob size")
        fig.tight_layout()
        name = f"e6-{run['dir'].name}.png"
        fig.savefig(out / name)
        pyplot.close(fig)

        md.append(f"![E6]({name})")
        md.append(table(
            ["prompt tok", "runs", "cold prefill", "warm prefill", "checkpoint", "restore", "blob", "e2e speedup", "break-even"],
            [[x["prompt_tokens"], x["runs"], fmt(x["cold_prompt_s"], " s"), fmt(x["warm_prompt_s"], " s"),
              fmt(x["checkpoint_s"], " s"), fmt(x["restore_s"], " s"), fmt(x["blob_mb"], " MB", 0),
              fmt(x["end_to_end_speedup"], "×", 1), fmt(x.get("break_even_gbps"), " Gbit/s", 1)]
             for x in rows],
        ))

    return md


REPORTERS = {"e1": report_e1, "e2": report_e2, "e3": report_e3,
             "e4": report_e4, "e5": report_e5, "e6": report_e6}


def build(run_dirs, out_dir):

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pyplot = plt()
    by_experiment = defaultdict(list)

    for path in run_dirs:
        try:
            run = load_run(path)
        except (OSError, ValueError, KeyError) as exc:
            logger.warning(f"Skipping {path}: {exc}")
            continue
        by_experiment[run["experiment"]].append(run)

    md = ["# T3 benchmark report", ""]

    for experiment in sorted(by_experiment):
        runs = by_experiment[experiment]
        md += [line + "\n" for line in REPORTERS[experiment](runs, out, pyplot)]
        md.append("Runs: " + ", ".join(f"`{r['dir'].name}`" for r in runs) + "\n")

    (out / "report.md").write_text("\n".join(md))
    return out / "report.md"
