"""Shared helpers for the bench scripts: percentiles and plain-text tables."""

import json
import math


def percentile(values, p):

    values = sorted(v for v in values if v is not None and math.isfinite(v))

    if not values:
        return float("nan")

    # Nearest-rank, so P99 of 100 samples is the 99th, not an interpolation
    rank = max(1, math.ceil(p / 100 * len(values)))

    return values[rank - 1]


def p50(values):
    return percentile(values, 50)


def p99(values):
    return percentile(values, 99)


def fmt(value, digits=2):

    if isinstance(value, str):
        return value

    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "-"

    if isinstance(value, int):
        return str(value)

    return f"{value:.{digits}f}"


def md_table(rows, columns):
    """A Markdown table; columns are (header, key) pairs."""

    header = [label for label, _ in columns]
    body = [[fmt(row.get(key)) for _, key in columns] for row in rows]

    widths = [max(len(h), *(len(r[i]) for r in body)) for i, h in enumerate(header)]

    lines = ["| " + " | ".join(h.ljust(w) for h, w in zip(header, widths)) + " |"]
    lines.append("|" + "|".join("-" * (w + 2) for w in widths) + "|")
    lines += ["| " + " | ".join(c.rjust(w) for c, w in zip(r, widths)) + " |" for r in body]

    return "\n".join(lines)


def print_table(rows, columns, title=None):

    if title:
        print(f"\n## {title}\n")

    print(md_table(rows, columns))


def write_json(path, data):

    if path:
        with open(path, "w") as f:
            json.dump(data, f, indent=2, default=str)
        print(f"\nWrote {path}")
