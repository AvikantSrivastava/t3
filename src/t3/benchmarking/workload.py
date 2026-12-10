"""Prompt workloads, built once and frozen, so every experiment and every
repetition sends the same inputs.

pool.jsonl        real prompts from one dataset: {id, text, chars, tokens}
fixed-<N>.jsonl   real prompts cut to exactly N tokens with the served model's
                  own tokenizer (llama-server /tokenize and /detokenize)

When too few prompts reach N tokens, the shortfall is filled by joining real
prompts end to end before cutting; those lines carry "stitched": true.
"""

import argparse
import hashlib
import json
import logging
import random
from pathlib import Path

from t3.benchmarking.clients import detokenize, tokenize

logger = logging.getLogger(__name__)


def prompt_id(text):

    return "p" + hashlib.sha1(text.encode()).hexdigest()[:10]


def write_jsonl(path, rows):

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w") as out:
        for row in rows:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")

    return path


def load_items(path):

    with Path(path).open() as file:
        return [json.loads(line) for line in file if line.strip()]


def build_pool(*, hf_dataset=None, hf_config=None, split="train", from_file=None,
               field=None, limit=5000, engine=None, min_chars=1):
    """Real prompts from a Hugging Face dataset or a local file (any format
    `chatter` reads), deduplicated, optionally with token counts."""

    from t3.devtools.chatter import load_prompts

    texts = load_prompts(
        argparse.Namespace(
            hf_dataset=hf_dataset,
            hf_config=hf_config,
            split=split,
            from_file=from_file,
            field=field,
            limit=limit,
            max_prompt_chars=None,
        )
    )

    seen, pool = set(), []

    for text in texts:
        text = text.strip()
        if len(text) < min_chars or text in seen:
            continue
        seen.add(text)
        pool.append({"id": prompt_id(text), "text": text, "chars": len(text), "tokens": None})

    if engine:
        for row in pool:
            row["tokens"] = len(tokenize(engine, row["text"]))

    return pool


def cut_to_tokens(engine, text, n):
    """Exactly-n-token prefix of `text`, or None if it is shorter."""

    tokens = tokenize(engine, text)

    if len(tokens) < n:
        return None

    cut = detokenize(engine, tokens[:n])
    actual = len(tokenize(engine, cut))
    return cut, actual


def fixed_length_set(pool, engine, n, count, seed=0):
    """`count` prompts of exactly n tokens, cut from real prompts."""

    if not pool:
        raise SystemExit("The prompt pool is empty")

    rng = random.Random(seed + n)
    order = pool[:]
    rng.shuffle(order)

    # Prefer prompts already known to be long enough; stitch only for the shortfall
    if all(row.get("tokens") is not None for row in order):
        candidates = [row for row in order if row["tokens"] >= n]
    else:
        candidates = order

    out = []

    for row in candidates:
        if len(out) >= count:
            break
        result = cut_to_tokens(engine, row["text"], n)
        if result is None:
            continue
        text, actual = result
        out.append(
            {"id": f"{row['id']}-{n}", "source_ids": [row["id"]], "target_tokens": n,
             "tokens": actual, "stitched": False, "text": text}
        )

    natural = len(out)

    while len(out) < count:
        parts, ids, total = [], [], 0
        while total < n * 1.1:
            row = rng.choice(pool)
            parts.append(row["text"])
            ids.append(row["id"])
            total += row.get("tokens") or len(row["text"]) // 4
        result = cut_to_tokens(engine, "\n\n".join(parts), n)
        if result is None:
            continue
        text, actual = result
        out.append(
            {"id": f"s{len(out)}-{n}", "source_ids": ids, "target_tokens": n,
             "tokens": actual, "stitched": True, "text": text}
        )

    if natural < count:
        logger.warning(f"{n} tokens: {natural} natural prompts, {count - natural} stitched")

    return out
