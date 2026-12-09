"""kvbench: measure what KV-cache checkpointing saves, per prompt.

Each run erases the slot on both engines, runs the prompt cold on the source,
checkpoints the source slot through its agent, restores it onto the target
through the target's agent, then runs the same prompt warm on the target.
Transfers are also projected onto real network links (--gbps), since the dev
stack moves blobs within one host. Needs llama-server (the fake engine
reports no timings).
"""

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

import requests


def post(url, payload=None, timeout=600):

    start = time.perf_counter()

    try:
        response = requests.post(url, json=payload, timeout=timeout)
    except requests.RequestException as exc:
        raise SystemExit(f"POST {url} failed: {exc}") from exc

    if not response.ok:
        raise SystemExit(f"POST {url} -> {response.status_code}: {response.text[:300]}")

    return response.json(), time.perf_counter() - start


def node_id(agent):

    return requests.get(f"{agent}/swim/members", timeout=10).json()["node_id"]


def complete(engine, prompt, args):

    body, request_s = post(
        f"{engine}/v1/chat/completions",
        {
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": args.max_tokens,
            "id_slot": args.slot,
        },
    )

    if "timings" not in body:
        raise SystemExit(f"{engine} returned no timings; kvbench needs llama-server")

    timings = body["timings"]

    return {
        "prompt_n": timings["prompt_n"],
        "cache_n": timings.get("cache_n", 0),
        "prompt_s": timings["prompt_ms"] / 1000,
        "request_s": request_s,
    }


def run_once(prompt, source_node, args):

    for engine in (args.source_engine, args.target_engine):
        post(f"{engine}/slots/{args.slot}?action=erase")

    cold = complete(args.source_engine, prompt, args)
    saved, checkpoint_s = post(f"{args.source_agent}/checkpoints/slots/{args.slot}")
    restored, restore_s = post(
        f"{args.target_agent}/checkpoints/slots/{args.slot}/restore",
        {"node": source_node},
    )
    warm = complete(args.target_engine, prompt, args)

    return {
        "tokens": saved["n_tokens"],
        "blob_mb": saved["n_bytes"] / 1e6,
        "cold_prompt_s": cold["prompt_s"],
        "cold_request_s": cold["request_s"],
        "warm_prompt_s": warm["prompt_s"],
        "warm_request_s": warm["request_s"],
        "checkpoint_s": checkpoint_s,
        "save_s": (saved.get("save_ms") or 0) / 1000,
        "restore_s": restore_s,
        "engine_restore_s": restored.get("timings", {}).get("restore_ms", 0) / 1000,
        "reuse": warm["cache_n"] / max(cold["prompt_n"], 1),
    }


def analyze(m, gbps):

    upload_s = max(m["checkpoint_s"] - m["save_s"], 0)
    download_s = max(m["restore_s"] - m["engine_restore_s"], 0)
    via_s = m["checkpoint_s"] + m["restore_s"] + m["warm_prompt_s"]

    upload_and_download_gbit = 2 * m["blob_mb"] * 8 / 1000
    network_free_s = m["save_s"] + m["engine_restore_s"] + m["warm_prompt_s"]
    transfer_budget_s = m["cold_prompt_s"] - network_free_s

    return {
        "upload_s": upload_s,
        "download_s": download_s,
        "via_s": via_s,
        "prefill_speedup": m["cold_prompt_s"] / max(m["warm_prompt_s"], 1e-6),
        "end_to_end_speedup": m["cold_prompt_s"] / max(via_s, 1e-6),
        "measured_gbps": upload_and_download_gbit / max(upload_s + download_s, 1e-6),
        "break_even_gbps": (
            upload_and_download_gbit / transfer_budget_s
            if transfer_budget_s > 0
            else None
        ),
        "links": {
            g: (
                upload_and_download_gbit / g,
                m["cold_prompt_s"] / (network_free_s + upload_and_download_gbit / g),
            )
            for g in gbps
        },
    }


def box(rows, header=None):

    table = ([header] if header else []) + rows
    widths = [max(len(row[i]) for row in table) for i in range(len(table[0]))]

    def rule(left, mid, right):
        return left + mid.join("─" * (w + 2) for w in widths) + right

    def line(row):
        return (
            "│"
            + "│".join(
                f" {cell:<{w}} " if i == 0 else f" {cell:>{w}} "
                for i, (cell, w) in enumerate(zip(row, widths))
            )
            + "│"
        )

    out = [rule("┌", "┬", "┐")]
    if header:
        out += [line(header), rule("├", "┼", "┤")]
    out += [line(row) for row in rows] + [rule("└", "┴", "┘")]

    return "\n".join(out)


def ms(seconds):

    return f"{seconds * 1000:.0f} ms"


def report(label, m, a, runs, src, dst):

    per_token_kb = m["blob_mb"] * 1000 / max(m["tokens"], 1)
    print(
        f"\n━━ {label} · {m['tokens']:.0f} tokens · {m['blob_mb']:.0f} MB blob "
        f"({per_token_kb:.0f} KB/token) · median of {runs} run{'s' * (runs > 1)}"
    )

    print(
        box(
            [
                [f"{src} cold", ms(m["cold_prompt_s"]), f"{m['cold_request_s']:.2f} s"],
                [
                    f"{dst} after restore",
                    ms(m["warm_prompt_s"]),
                    f"{m['warm_request_s']:.2f} s",
                ],
            ],
            ["", "prompt processing", "whole request"],
        )
    )

    print(f"\nTransfer {src} → blob store → {dst}")
    print(
        box(
            [
                [f"engine save on {src}", ms(m["save_s"])],
                [f"upload {src} → blob store", ms(a["upload_s"])],
                [f"download blob store → {dst}", ms(a["download_s"])],
                [f"engine restore on {dst}", ms(m["engine_restore_s"])],
                [f"warm prompt on {dst}", ms(m["warm_prompt_s"])],
                ["total via checkpoint", ms(a["via_s"])],
                ["recompute instead (cold prompt)", ms(m["cold_prompt_s"])],
            ],
            ["step", "time"],
        )
    )

    print("\nSimulated links (the blob crosses twice: upload, then download)")
    print(
        box(
            [
                [
                    f"{g:g} Gbit/s",
                    f"{t:.2f} s",
                    f"{x:.1f}×",
                    "faster" if x > 1 else "slower",
                ]
                for g, (t, x) in a["links"].items()
            ],
            ["link", "transfer", "end to end", "than recompute"],
        )
    )

    verdict = (
        f"pays off above {a['break_even_gbps']:.1f} Gbit/s"
        if a["break_even_gbps"]
        else "never pays off: engine save + restore + warm prompt already cost more than recomputing"
    )
    print(
        f"- Prompt processing is {a['prefill_speedup']:.1f}× faster: "
        f"{ms(m['cold_prompt_s'])} down to {ms(m['warm_prompt_s'])}.\n"
        f"- End to end {a['end_to_end_speedup']:.1f}×: {ms(a['via_s'])} via checkpoint "
        f"against {ms(m['cold_prompt_s'])} to recompute.\n"
        f"- Measured transfer ran at {a['measured_gbps']:.1f} Gbit/s; within one host that is "
        f"disk and HTTP speed, not a network.\n"
        f"- {dst} took {m['reuse']:.0%} of the prompt from the restored cache.\n"
        f"- Checkpointing {verdict}."
    )


def summary(results):

    print("\n━━ Summary")
    print(
        box(
            [
                [
                    label,
                    f"{m['tokens']:.0f}",
                    f"{m['blob_mb']:.0f}",
                    ms(m["cold_prompt_s"]),
                    ms(a["via_s"]),
                    f"{a['prefill_speedup']:.1f}×",
                    f"{a['end_to_end_speedup']:.1f}×",
                    f"{a['break_even_gbps']:.1f}" if a["break_even_gbps"] else "never",
                    f"{m['reuse']:.0%}",
                ]
                for label, m, a in results
            ],
            [
                "prompt",
                "tokens",
                "blob MB",
                "cold",
                "via ckpt",
                "prefill",
                "e2e",
                "break-even Gbit/s",
                "reuse",
            ],
        )
    )

    tokens = [m["tokens"] for _, m, _ in results]

    if len(set(tokens)) > 1:
        fit = statistics.linear_regression(
            tokens, [m["blob_mb"] for _, m, _ in results]
        )
        print(
            f"- Blob size ≈ {fit.intercept:.0f} MB fixed + {fit.slope * 1000:.0f} KB per token; "
            f"the fixed part is why short prompts gain least."
        )


def load_prompts(args):

    if args.file:
        return [(path.name, path.read_text()) for path in map(Path, args.file)]

    source = "".join(
        p.read_text() for p in sorted(Path(__file__).parents[1].rglob("*.py"))
    )

    if max(args.chars) > len(source):
        print(
            f"note: only {len(source)} chars of source; larger sizes are capped",
            file=sys.stderr,
        )

    return [(f"{n} chars", "Summarize this code:\n\n" + source[:n]) for n in args.chars]


def main():

    p = argparse.ArgumentParser(prog="kvbench", description=__doc__)
    p.add_argument(
        "--file", nargs="+", help="prompt files, one prompt each (default: source code)"
    )
    p.add_argument(
        "--chars",
        nargs="+",
        type=int,
        default=[2000, 5000, 10000, 20000],
        help="default prompt sizes in characters, ~4 chars per token",
    )
    p.add_argument(
        "--repeat", type=int, default=3, help="runs per prompt; reports show medians"
    )
    p.add_argument(
        "--gbps",
        nargs="+",
        type=float,
        default=[1, 10, 25, 100],
        help="network links to simulate, in Gbit/s",
    )
    p.add_argument("--max-tokens", type=int, default=16)
    p.add_argument("--slot", type=int, default=0)
    p.add_argument("--source-engine", default="http://localhost:4001")
    p.add_argument("--source-agent", default="http://localhost:19001")
    p.add_argument("--target-engine", default="http://localhost:4002")
    p.add_argument("--target-agent", default="http://localhost:19002")
    p.add_argument("--out", help="append one JSON line per run")
    args = p.parse_args()

    src, dst = node_id(args.source_agent), node_id(args.target_agent)
    out = open(args.out, "a") if args.out else None
    results = []

    for label, prompt in load_prompts(args):
        runs = []

        for i in range(args.repeat):
            run = run_once(prompt, src, args)
            runs.append(run)
            e2e = analyze(run, args.gbps)["end_to_end_speedup"]
            print(f"{label} run {i + 1}/{args.repeat}: e2e {e2e:.1f}×", file=sys.stderr)

            if out:
                out.write(json.dumps({"prompt": label, "run": i, **run}) + "\n")

        medians = {key: statistics.median(run[key] for run in runs) for key in runs[0]}
        analysis = analyze(medians, args.gbps)
        report(label, medians, analysis, args.repeat, src, dst)
        results.append((label, medians, analysis))

    if out:
        out.close()

    summary(results)
