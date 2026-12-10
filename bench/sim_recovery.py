"""RQ3: recovery time, wasted GPU work, lost/repeated tokens and no-crash
overhead for each recovery strategy, swept over the crash point.

None of these strategies exist in T3 yet (today the gateway never retries and
the agent waits up to 120 s on a dead engine), so this is a model. The parts
that come from the real system: failure detection times from
bench/measure_gossip.py (--gossip-json), and the engine speeds shared with
bench/sim_routing.py (replace with bench/calibrate_engine.py output).

Strategies, all measured from the crash to the next *new* token at the client:

  none        no fault tolerance: the request fails.
  restart     resend the prompt elsewhere, regenerate every token.
  token_log   resend prompt + tokens streamed so far; the new engine prefills
              them (prefill is far faster than decode) and continues.
  hot_switch  restore the last KV checkpoint shipped to the shared store
              (llama.cpp slot save/restore), prefill only the tokens after it
              from the token log, continue.

    uv run bench/sim_recovery.py --gossip-json kill.json
    uv run bench/sim_recovery.py --failure hang --gossip-json hang.json
    uv run bench/sim_recovery.py --checkpoint-every 64 --model small
"""

import argparse
import json
import math
import random

from benchlib import p50, p99, print_table, write_json
from sim_routing import ENGINE, load_profile
from t3.routing.domain.complexity import LARGE, SMALL

# Bytes of KV cache per token at f16: 2 (K,V) x layers x kv_heads x head_dim x 2
KV_BYTES = {
    SMALL: 2 * 16 * 8 * 64 * 2,  # Llama-3.2-1B: 32 KiB
    LARGE: 2 * 32 * 8 * 128 * 2,  # Llama-3.1-8B: 128 KiB
}

STRATEGIES = ["none", "restart", "token_log", "hot_switch"]


def decode_rate(model_type, slots, batch_penalty):

    step = ENGINE[model_type][0] / 1000 * (1 + batch_penalty * (slots - 1))
    return 1 / step


def detection_samples(args):

    if args.gossip_json:
        with open(args.gossip_json) as f:
            trials = json.load(f)["trials"]
        samples = [t["suspect_first"] for t in trials if math.isfinite(t["suspect_first"])]
        if samples:
            return samples

    # Engine process crash with its agent alive: the open HTTP connection is
    # reset, so the agent knows at once.
    return [0.005]


def recover(strategy, k, prompt, args, model_type, detect):
    """Returns (seconds to next new token, prefill tokens redone,
    decode tokens redone, lost tokens, repeated tokens)."""

    D = decode_rate(model_type, args.slots, args.batch_penalty)
    R = ENGINE[model_type][1]
    B = KV_BYTES[model_type]
    next_token = 1 / D

    if strategy == "none":
        return math.inf, prompt, k, args.output - k, 0

    if strategy == "restart":
        # The client already has k tokens; a sampled rerun will not reproduce
        # them, so the client sees them again.
        return detect + prompt / R + k / D + next_token, prompt, k, 0, k

    if strategy == "token_log":
        return detect + (prompt + k) / R + next_token, prompt + k, 0, 0, 0

    # hot_switch: checkpoints right after prefill (c=0), then every C decoded
    # tokens. One is usable only once its upload to the shared store is done.
    C = args.checkpoint_every
    c = (k // C) * C
    while c > 0:
        upload = (prompt + c) * B / args.net_bw
        if (k - c) / D >= upload:
            break
        c -= C

    nbytes = (prompt + c) * B
    restore = nbytes / args.net_bw + nbytes / args.disk_bw + args.save_fixed_ms / 1000
    return detect + restore + (k - c) / R + next_token, k - c, 0, 0, 0


def no_crash_overhead(args, model_type):
    """Fraction of decode time lost to checkpointing when nothing fails.

    llama-server runs slot save in its main loop, so a save on one slot stalls
    every slot on that server: with S busy slots, stalls arrive S times as
    often as for one request."""

    D = decode_rate(model_type, args.slots, args.batch_penalty)
    B = KV_BYTES[model_type]
    prompt, N, C = args.prompt, args.output, args.checkpoint_every

    stall = sum(
        args.save_fixed_ms / 1000 + (prompt + c) * B / args.disk_bw
        for c in range(C, N + 1, C)
    )
    busy = N / D

    return 100 * args.slots * stall / busy


RECOVERY_COLUMNS = [
    ("model", "model"), ("crash at", "crash_at"), ("strategy", "strategy"),
    ("recovery p50 s", "recovery_p50"), ("recovery p99 s", "recovery_p99"),
    ("+E2E %", "slowdown_%"), ("prefill redone", "redo_prefill"),
    ("decode redone", "redo_decode"), ("wasted GPU s", "wasted_gpu_s"),
    ("lost tok", "lost"), ("repeated tok", "repeated"),
]

OVERHEAD_COLUMNS = [
    ("model", "model"), ("checkpoint every", "every"),
    ("hot_switch overhead %", "hot_switch_%"),
    ("token_log overhead %", "token_log_%"),
    ("final checkpoint MB", "ckpt_MB"),
]


def build_parser():

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", choices=[SMALL, LARGE, "both"], default="both")
    parser.add_argument("--prompt", type=int, default=400, help="prompt tokens")
    parser.add_argument("--output", type=int, default=800, help="output tokens")
    parser.add_argument("--crash-points", type=float, nargs="+",
                        default=[0.1, 0.25, 0.5, 0.75, 0.9])
    parser.add_argument("--checkpoint-every", type=int, default=256,
                        help="decoded tokens between KV checkpoints (T3 checkpoints"
                        " between 256-token segments)")
    parser.add_argument("--net-bw", type=float, default=1.25e9,
                        help="bytes/s to the shared KV store (10 GbE)")
    parser.add_argument("--disk-bw", type=float, default=2e9,
                        help="bytes/s writing/reading --slot-save-path")
    parser.add_argument("--save-fixed-ms", type=float, default=5)
    parser.add_argument("--slots", type=int, default=4)
    parser.add_argument("--batch-penalty", type=float, default=0.08)
    parser.add_argument("--gossip-json",
                        help="measure_gossip.py output; its suspect times are the detection delay")
    parser.add_argument("--engine-profile",
                        help="calibrate_engine.py output; also sets disk bandwidth and save cost")
    parser.add_argument("--samples", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--json")
    return parser


def run_recovery(args, detects=None):
    """Recovery rows per model, crash point and strategy, plus no-crash
    overhead rows. `detects` (detection delays, s) overrides --gossip-json."""

    if args.engine_profile:
        profile = load_profile(args.engine_profile)
        measured = [p for p in profile.values() if p.get("save_bytes_per_s")]
        if measured:
            args.disk_bw = min(p["save_bytes_per_s"] for p in measured)
            args.save_fixed_ms = max(p["save_fixed_ms"] for p in measured)

    rng = random.Random(args.seed)
    detects = detects or detection_samples(args)
    models = [SMALL, LARGE] if args.model == "both" else [args.model]

    rows = []
    for model_type in models:
        D = decode_rate(model_type, args.slots, args.batch_penalty)
        R = ENGINE[model_type][1]
        clean = args.prompt / R + args.output / D

        for f in args.crash_points:
            for strategy in STRATEGIES:
                times, prefill, decode, lost, repeated = [], [], [], [], []
                for _ in range(args.samples):
                    # Jitter the crash point by one checkpoint interval
                    k = int(f * args.output + rng.uniform(0, args.checkpoint_every)) - args.checkpoint_every // 2
                    k = max(1, min(args.output - 1, k))
                    t, pf, dc, lo, rp = recover(
                        strategy, k, args.prompt, args, model_type, rng.choice(detects)
                    )
                    times.append(t)
                    prefill.append(pf)
                    decode.append(dc)
                    lost.append(lo)
                    repeated.append(rp)

                failed = strategy == "none"
                rows.append({
                    "model": model_type,
                    "fraction": f,
                    "crash_at": f"{int(f * 100)}%",
                    "strategy": strategy,
                    "recovery_p50": "failed" if failed else p50(times),
                    "recovery_p99": "failed" if failed else p99(times),
                    "slowdown_%": "failed" if failed else 100 * p50(times) / clean,
                    "redo_prefill": p50(prefill),
                    "redo_decode": p50(decode),
                    "wasted_gpu_s": p50([p / R + d / D for p, d in zip(prefill, decode)]),
                    "lost": p50(lost),
                    "repeated": p50(repeated),
                })

    overhead_rows = []
    for model_type in models:
        for C in (64, 128, 256, 512, 1024):
            args_c = argparse.Namespace(**{**vars(args), "checkpoint_every": C})
            overhead_rows.append({
                "model": model_type,
                "every": C,
                "hot_switch_%": no_crash_overhead(args_c, model_type),
                "token_log_%": 0.0,
                "ckpt_MB": (args.prompt + args.output) * KV_BYTES[model_type] / 1e6,
            })

    return {"detection": {"p50": p50(detects), "p99": p99(detects)},
            "rows": rows, "overhead": overhead_rows}


def main():

    args = build_parser().parse_args()
    result = run_recovery(args)

    print(
        f"Detection: p50 {result['detection']['p50']:.3f}s,"
        f" p99 {result['detection']['p99']:.3f}s"
        f" ({'measured' if args.gossip_json else 'engine crash, connection reset'})"
    )
    print_table(
        result["rows"], RECOVERY_COLUMNS,
        title=f"Recovery, prompt {args.prompt} + output {args.output} tokens,"
        f" checkpoint every {args.checkpoint_every}",
    )
    print_table(
        result["overhead"], OVERHEAD_COLUMNS,
        title=f"No-crash overhead ({args.slots} busy slots per server; target < 5%)",
    )

    write_json(args.json, {"args": vars(args), **result})


if __name__ == "__main__":
    main()
