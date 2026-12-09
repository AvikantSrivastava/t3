import argparse
import itertools
import json
import threading
import time
from functools import partial
from pathlib import Path

import requests

PROMPT_FIELDS = "messages conversations prompt instruction question text".split()
MAX_PROMPTS = 1000
BOOK_DATASET = "emozilla/pg19"
MIN_BOOK_CHARS = 200_000
PASSAGE_CHARS = 4000
PASSAGE_TOKENS = 1280
RETRY_SECONDS = 5
REPORT_SECONDS = 10
TIMEOUT_SECONDS = 300
FILE_FORMATS = {".json": "json", ".jsonl": "json", ".csv": "csv", ".parquet": "parquet"}


def to_prompt(value):

    if not isinstance(value, list):
        return value if isinstance(value, str) else None

    user_turns = [
        t for t in value if (t.get("role") or t.get("from")) in {"user", "human"}
    ]
    first = (user_turns or value)[0]
    return first.get("content") or first.get("value")


def load_prompts(args):

    from datasets import load_dataset

    if args.hf_dataset:
        rows = load_dataset(args.hf_dataset, split=args.split, streaming=True)
    else:
        kind = FILE_FORMATS.get(Path(args.from_file).suffix, "text")
        rows = load_dataset(
            kind, data_files=args.from_file, split="train", streaming=True
        )

    prompts = []

    for row in rows.take(MAX_PROMPTS):
        field = next((f for f in PROMPT_FIELDS if f in row), None)
        if prompt := to_prompt(row.get(field)):
            prompts.append(prompt[: args.max_prompt_chars])

    if not prompts:
        raise SystemExit(f"No prompts found in any of {PROMPT_FIELDS}")

    return prompts


def load_books(count):

    from datasets import load_dataset

    books = load_dataset(BOOK_DATASET, split="test", streaming=True)
    return list(
        books.filter(lambda book: len(book["text"]) >= MIN_BOOK_CHARS).take(count)
    )


def read_book(node, book, n_ctx, args, ask, stop):

    title, text = book["short_book_title"], book["text"]
    turns = max(n_ctx // (PASSAGE_TOKENS + args.max_tokens), 2)
    interval = args.duration / turns
    start = time.monotonic()
    messages = []

    for turn in range(turns):
        if turn == turns - 1:
            question = (
                "Think back to part 1. What happened there, and how does it "
                "connect to the latest part? Answer in a short paragraph."
            )
        else:
            passage = text[turn * PASSAGE_CHARS : (turn + 1) * PASSAGE_CHARS]
            question = (
                f"Part {turn + 1} of '{title}':\n\n{passage}\n\n"
                "In two sentences, what is new here compared to the earlier parts?"
            )
        messages.append({"role": "user", "content": question})

        while True:
            record, answer = ask(node, messages)
            if record["ok"]:
                break
            print(f"{node} turn {turn + 1}/{turns} failed: {record['error']}; retrying")
            if stop.wait(RETRY_SECONDS):
                return

        messages.append({"role": "assistant", "content": answer})
        print(
            f"{time.strftime('%H:%M:%S')} {node} turn {turn + 1}/{turns}  "
            f"context {record['context']}/{n_ctx} tokens  "
            f"cached {record['cached']}  ttft {record['ttft'] or 0:.2f}s\n"
            f"    {' '.join(answer.split())}",
            flush=True,
        )

        if stop.wait(max(start + (turn + 1) * interval - time.monotonic(), 0)):
            return


def send(session, node, messages, args):

    record = {
        "node": node,
        "started_at": time.time(),
        "ok": False,
        "ttft": None,
        "tokens": 0,
        "context": None,
        "cached": None,
    }
    answer = ""
    start = time.perf_counter()

    try:
        with session.post(
            f"{node}/v1/chat/completions",
            json={
                "messages": messages,
                "max_tokens": args.max_tokens,
                "temperature": 0.7,
                "stream": True,
                "chat_template_kwargs": (
                    {"enable_thinking": False} if args.long_context else {}
                ),
            },
            stream=True,
            timeout=TIMEOUT_SECONDS,
        ) as response:
            response.raise_for_status()

            for line in response.iter_lines():
                if not line.startswith(b"data: ") or line == b"data: [DONE]":
                    continue
                chunk = json.loads(line[6:])
                if timings := chunk.get("timings"):
                    record["cached"] = timings.get("cache_n", 0)
                    record["context"] = (
                        record["cached"] + timings["prompt_n"] + timings["predicted_n"]
                    )
                delta = (chunk.get("choices") or [{}])[0].get("delta", {})
                answer += delta.get("content") or ""
                if delta.get("content") or delta.get("reasoning_content"):
                    record["ttft"] = record["ttft"] or time.perf_counter() - start
                    record["tokens"] += 1

        record["ok"] = True

    except (requests.RequestException, ValueError) as exc:
        record["error"] = str(exc)[:200]

    record["latency"] = time.perf_counter() - start
    return record, answer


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


def parse_args():

    p = argparse.ArgumentParser(
        prog="chatter", description="Load T3 engines with chat requests"
    )
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--hf-dataset", help="Hugging Face dataset name")
    source.add_argument(
        "--from-file", help=".jsonl/.json/.csv/.parquet, else one prompt per line"
    )
    source.add_argument(
        "--long-context",
        action="store_true",
        help="read a book per node in one growing conversation",
    )
    p.add_argument("--split", default="train")
    p.add_argument("--max-prompt-chars", type=int)
    p.add_argument(
        "--nodes", nargs="+", required=True, help="engine URLs, e.g. localhost:4001"
    )
    p.add_argument(
        "--duration", type=float, help="seconds to run (--long-context: 1200)"
    )
    p.add_argument("--requests", type=int, help="total requests to send")
    p.add_argument("--max-tokens", type=int, default=256)
    p.add_argument("--out", help="append one JSON line per request")
    return p.parse_args()


def main():

    args = parse_args()
    nodes = [n.rstrip("/") if "://" in n else f"http://{n}" for n in args.nodes]
    if args.long_context:
        args.duration = args.duration or 1200
        books = dict(zip(nodes, load_books(len(nodes))))
    else:
        prompts = itertools.cycle(load_prompts(args))
    sent = itertools.count()
    records, lock, stop = [], threading.Lock(), threading.Event()
    out = open(args.out, "a") if args.out else None

    def ask(session, node, messages):
        record, answer = send(session, node, messages, args)
        with lock:
            records.append(record)
            if out:
                out.write(json.dumps(record) + "\n")
        return record, answer

    def converse(node):
        session = requests.Session()
        try:
            slots = session.get(f"{node}/slots", timeout=10)
            slots.raise_for_status()
            n_ctx = slots.json()[0]["n_ctx"]
        except requests.RequestException as exc:
            print(f"{node} skipped: {exc}")
            return
        read_book(node, books[node], n_ctx, args, partial(ask, session), stop)

    def worker(node):
        session = requests.Session()
        while not stop.is_set() and (
            args.requests is None or next(sent) < args.requests
        ):
            messages = [{"role": "user", "content": next(prompts)}]
            record, _ = ask(session, node, messages)
            if not record["ok"]:
                stop.wait(1)

    target = converse if args.long_context else worker
    threads = [threading.Thread(target=target, args=(n,), daemon=True) for n in nodes]
    for t in threads:
        t.start()

    start = last = time.monotonic()

    try:
        while any(t.is_alive() for t in threads):
            time.sleep(0.5)
            if args.duration and time.monotonic() - start > args.duration:
                stop.set()
            if not args.long_context and time.monotonic() - last > REPORT_SECONDS:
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
