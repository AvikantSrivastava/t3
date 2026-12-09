"""chatter: load T3 engines with dataset prompts, parallel across nodes and
sequential per node, until --duration, --requests or Ctrl-C."""

import argparse
import itertools
import json
import threading
import time
from pathlib import Path

import requests

PROMPT_FIELDS = (
    "messages",
    "conversations",
    "prompt",
    "instruction",
    "question",
    "text",
)
FILE_FORMATS = {".json": "json", ".jsonl": "json", ".csv": "csv", ".parquet": "parquet"}


def first_user_message(turns):

    user_turns = [
        t for t in turns if (t.get("role") or t.get("from")) in {"user", "human"}
    ]
    first = (user_turns or turns)[0]
    return first.get("content") or first.get("value")


def to_prompt(value):

    if isinstance(value, list):
        return first_user_message(value)

    return value if isinstance(value, str) else None


def load_prompts(args):

    from datasets import load_dataset

    if args.hf_dataset:
        ds = load_dataset(
            args.hf_dataset, args.hf_config, split=args.split, streaming=True
        )
    else:
        kind = FILE_FORMATS.get(Path(args.from_file).suffix, "text")
        ds = load_dataset(
            kind, data_files=args.from_file, split="train", streaming=True
        )

    prompts, row = [], {}

    for row in ds.take(args.limit):
        field = args.field or next((f for f in PROMPT_FIELDS if f in row), None)
        if prompt := to_prompt(row.get(field)):
            prompts.append(prompt[: args.max_prompt_chars])

    if not prompts:
        raise SystemExit(
            f"No prompts found; choose a column with --field ({list(row)})"
        )

    return prompts


def send(session, node, prompt, args):

    record = {
        "node": node,
        "started_at": time.time(),
        "ok": False,
        "ttft": None,
        "tokens": 0,
    }
    start = time.perf_counter()

    try:
        with session.post(
            f"{node}/v1/chat/completions",
            json={
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": args.max_tokens,
                "temperature": args.temperature,
                "stream": True,
            },
            stream=True,
            timeout=args.timeout,
        ) as response:
            response.raise_for_status()

            for line in response.iter_lines():
                if not line.startswith(b"data: ") or line == b"data: [DONE]":
                    continue
                delta = (json.loads(line[6:]).get("choices") or [{}])[0].get(
                    "delta", {}
                )
                if delta.get("content") or delta.get("reasoning_content"):
                    record["ttft"] = record["ttft"] or time.perf_counter() - start
                    record["tokens"] += 1

        record["ok"] = True

    except (requests.RequestException, ValueError) as exc:
        record["error"] = str(exc)[:200]

    record["latency"] = time.perf_counter() - start
    return record


def report(records, nodes, elapsed):

    def pct(values, q):
        return f"{sorted(values)[int(q * len(values))]:.2f}s" if values else "-"

    for node in nodes:
        mine = [r for r in records if r["node"] == node]
        ok = [r for r in mine if r["ok"]]
        print(
            f"{node:<26} reqs {len(mine):>5}  err {len(mine) - len(ok):>4}  "
            f"p50 {pct([r['latency'] for r in ok], 0.5):>6}  "
            f"p95 {pct([r['latency'] for r in ok], 0.95):>6}  "
            f"ttft50 {pct([r['ttft'] for r in ok if r['ttft']], 0.5):>6}  "
            f"tok/s {sum(r['tokens'] for r in ok) / elapsed:>6.1f}"
        )


def main():

    p = argparse.ArgumentParser(prog="chatter", description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--hf-dataset", help="Hugging Face dataset name")
    source.add_argument(
        "--from-file", help=".jsonl/.json/.csv/.parquet, else one prompt per line"
    )
    p.add_argument("--hf-config")
    p.add_argument("--split", default="train")
    p.add_argument("--field", help=f"prompt column (default: first of {PROMPT_FIELDS})")
    p.add_argument("--limit", type=int, default=1000, help="rows to load")
    p.add_argument("--max-prompt-chars", type=int)
    p.add_argument(
        "--nodes", nargs="+", required=True, help="engine URLs, e.g. localhost:4001"
    )
    p.add_argument("--duration", type=float, help="seconds to run")
    p.add_argument("--requests", type=int, help="total requests to send")
    p.add_argument("--max-tokens", type=int, default=256)
    p.add_argument("--temperature", type=float, default=0.7)
    p.add_argument("--timeout", type=float, default=300)
    p.add_argument("--report-every", type=float, default=10)
    p.add_argument("--out", help="append one JSON line per request")
    args = p.parse_args()

    nodes = [n.rstrip("/") if "://" in n else f"http://{n}" for n in args.nodes]
    prompts = itertools.cycle(load_prompts(args))
    sent = itertools.count()
    records, lock, stop = [], threading.Lock(), threading.Event()
    out = open(args.out, "a") if args.out else None

    def worker(node):
        session = requests.Session()
        while not stop.is_set() and (
            args.requests is None or next(sent) < args.requests
        ):
            record = send(session, node, next(prompts), args)
            with lock:
                records.append(record)
                if out:
                    out.write(json.dumps(record) + "\n")
            if not record["ok"]:
                stop.wait(1)

    threads = [threading.Thread(target=worker, args=(n,), daemon=True) for n in nodes]
    for t in threads:
        t.start()

    start = last = time.monotonic()

    try:
        while any(t.is_alive() for t in threads):
            time.sleep(0.5)
            if args.duration and time.monotonic() - start > args.duration:
                stop.set()
            if time.monotonic() - last > args.report_every:
                last = time.monotonic()
                print(f"--- {time.strftime('%H:%M:%S')}")
                report(records, nodes, last - start)
    except KeyboardInterrupt:
        stop.set()
        print("\nStopping after in-flight requests (Ctrl-C again to quit)")
        for t in threads:
            t.join()

    print(f"=== total, {time.monotonic() - start:.0f}s")
    report(records, nodes, time.monotonic() - start)
    if out:
        out.close()
