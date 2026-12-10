"""Measure a real llama-server so the simulators use real numbers: decode
speed and how it degrades with batch size, prefill speed, time to first
token, and KV slot save/restore cost (the hot-switching building block).

Start llama-server with --parallel 4 --slot-save-path DIR, then:

    uv run bench/calibrate_engine.py --url http://127.0.0.1:8080 \\
        --model-type large --profile engine_profile.json

Run once per model; results merge into the same profile file, which
sim_routing.py and sim_recovery.py read with --engine-profile.
"""

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from benchlib import p50, print_table

TEXT = (
    "The history of distributed systems is a story of trading consistency for "
    "availability, latency for durability, and simplicity for scale. "
) * 400


def post(url, path, timeout=600, **kwargs):

    r = requests.post(f"{url}{path}", timeout=timeout, **kwargs)
    r.raise_for_status()
    return r.json()


def prompt_tokens(url, n):

    tokens = post(url, "/tokenize", json={"content": TEXT})["tokens"]
    if len(tokens) < n:
        raise SystemExit(f"Need {n} prompt tokens, only have {len(tokens)}")
    return tokens[:n]


def complete(url, prompt, n_predict, slot=None, cache=False):

    body = {"prompt": prompt, "n_predict": n_predict, "cache_prompt": cache,
            "ignore_eos": True, "temperature": 0}
    if slot is not None:
        body["id_slot"] = slot
    return post(url, "/completion", json=body)["timings"]


def ttft(url, prompt_text, n_predict):

    started = time.perf_counter()
    with requests.post(
        f"{url}/v1/chat/completions",
        json={"messages": [{"role": "user", "content": prompt_text}],
              "max_tokens": n_predict, "stream": True},
        stream=True, timeout=600,
    ) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if line.startswith(b"data: ") and b'"content"' in line:
                return time.perf_counter() - started
    return float("nan")


def batch_speed(url, prompt, n_predict, batch):

    with ThreadPoolExecutor(batch) as pool:
        timings = list(pool.map(lambda _: complete(url, prompt, n_predict), range(batch)))

    return 1000 / p50([t["predicted_per_second"] for t in timings])


def slot_cost(url, tokens, slot, repeats):

    rows = []
    for n in tokens:
        prompt = prompt_tokens(url, n)
        for i in range(repeats):
            complete(url, prompt, 1, slot=slot, cache=True)
            name = f"t3-calibrate-{n}-{i}.bin"
            saved = post(url, f"/slots/{slot}?action=save", json={"filename": name})
            post(url, f"/slots/{slot}?action=erase")
            restored = post(url, f"/slots/{slot}?action=restore", json={"filename": name})
            rows.append({
                "tokens": saved["n_saved"],
                "bytes": saved["n_written"],
                "save_ms": saved["timings"]["save_ms"],
                "restore_ms": restored["timings"]["restore_ms"],
            })
    return rows


def fit(xs, ys):
    """Least-squares y = a + b x."""

    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / max(
        sum((x - mx) ** 2 for x in xs), 1e-12
    )
    return my - b * mx, b


def main():

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--model-type", choices=["small", "large"], required=True)
    parser.add_argument("--slots", type=int, default=4, help="llama-server --parallel")
    parser.add_argument("--prompt", type=int, default=512)
    parser.add_argument("--output", type=int, default=128)
    parser.add_argument("--slot-tokens", type=int, nargs="+", default=[256, 1024, 4096])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--skip-slots", action="store_true",
                        help="engine has no --slot-save-path")
    parser.add_argument("--profile", default="engine_profile.json")
    args = parser.parse_args()

    url = args.url.rstrip("/")
    prompt = prompt_tokens(url, args.prompt)

    complete(url, prompt, 8)  # warm up

    prefill = p50([complete(url, prompt, 1)["prompt_per_second"] for _ in range(args.repeats)])
    steps = {b: batch_speed(url, prompt, args.output, b) for b in range(1, args.slots + 1)}
    penalty = p50([(steps[b] / steps[1] - 1) / (b - 1) for b in steps if b > 1] or [0])
    first = p50([ttft(url, TEXT[: args.prompt * 4], 16) for _ in range(args.repeats)])

    result = {
        "decode_ms": steps[1],
        "prefill_tps": prefill,
        "batch_penalty": penalty,
        "ttft_s": first,
        "step_ms_by_batch": steps,
    }

    print_table(
        [{"batch": b, "step_ms": ms, "tok_s": 1000 / ms * b} for b, ms in steps.items()],
        [("batch", "batch"), ("ms/step", "step_ms"), ("total tok/s", "tok_s")],
        title=f"{args.model_type} decode",
    )
    print(f"\nprefill {prefill:.0f} tok/s, TTFT {first * 1000:.0f} ms"
          f" ({args.prompt}-token prompt), batch penalty {penalty:.3f}")

    if not args.skip_slots:
        rows = slot_cost(url, args.slot_tokens, 0, args.repeats)
        save_fixed, save_per_byte = fit([r["bytes"] for r in rows], [r["save_ms"] for r in rows])
        _, restore_per_byte = fit([r["bytes"] for r in rows], [r["restore_ms"] for r in rows])
        result.update(
            kv_bytes_per_token=p50([r["bytes"] / r["tokens"] for r in rows]),
            save_fixed_ms=max(save_fixed, 0),
            save_bytes_per_s=1000 / save_per_byte if save_per_byte > 0 else None,
            restore_bytes_per_s=1000 / restore_per_byte if restore_per_byte > 0 else None,
            slot_runs=rows,
        )
        print_table(
            rows,
            [("tokens", "tokens"), ("bytes", "bytes"), ("save ms", "save_ms"),
             ("restore ms", "restore_ms")],
            title="KV slot save/restore",
        )

    profile = {}
    if os.path.exists(args.profile):
        with open(args.profile) as f:
            profile = json.load(f)
    profile[args.model_type] = result
    with open(args.profile, "w") as f:
        json.dump(profile, f, indent=2)

    print(f"\nWrote {args.model_type} to {args.profile}."
          f" Use --batch-penalty {penalty:.3f} --slots {args.slots} in the simulators.")


if __name__ == "__main__":
    main()
