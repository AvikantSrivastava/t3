"""Turning raw records into numbers. Used by the experiments (summary.json)
and by the report, so both always agree."""

import statistics
from collections import defaultdict


def percentile(values, q):
    """Nearest-rank-with-interpolation percentile, q in [0, 100]."""

    values = sorted(v for v in values if v is not None)

    if not values:
        return None

    if len(values) == 1:
        return values[0]

    k = (len(values) - 1) * q / 100
    lo = int(k)
    hi = min(lo + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def median(values):

    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def summarize(records, slo_s=None):
    """Latency, throughput and error numbers for one group of requests."""

    ok = [r for r in records if r.get("status") == "ok"]
    sent = [r["sent_at"] for r in records if r.get("sent_at") is not None]
    done = [r["done_at"] for r in records if r.get("done_at") is not None]
    window = (max(done) - min(sent)) if sent and done else None
    latencies = [r.get("latency_s") for r in ok]
    tokens = sum(r.get("output_tokens") or 0 for r in ok)

    summary = {
        "requests": len(records),
        "ok": len(ok),
        "errors": len(records) - len(ok),
        "error_rate": (len(records) - len(ok)) / len(records) if records else None,
        "window_s": window,
        "throughput_rps": len(ok) / window if window else None,
        "output_tokens_per_s": tokens / window if window and tokens else None,
        "latency_p50_s": percentile(latencies, 50),
        "latency_p95_s": percentile(latencies, 95),
        "latency_p99_s": percentile(latencies, 99),
        "ttft_p50_s": percentile([r.get("ttft_s") for r in ok], 50),
        "ttft_p95_s": percentile([r.get("ttft_s") for r in ok], 95),
        "tpot_p50_s": percentile([r.get("tpot_s") for r in ok], 50),
        "tpot_p95_s": percentile([r.get("tpot_s") for r in ok], 95),
        "schedule_lag_p99_s": percentile([r.get("schedule_lag_s") for r in records], 99),
        "status_counts": count_by(records, "status"),
    }

    if slo_s is not None:
        good = [r for r in ok if r.get("latency_s") is not None and r["latency_s"] <= slo_s]
        summary["slo_s"] = slo_s
        summary["goodput_rps"] = len(good) / window if window else None
        summary["slo_attainment"] = len(good) / len(records) if records else None

    by_worker = count_by(ok, "worker")
    if any(by_worker):
        summary["by_worker"] = by_worker

    return summary


def count_by(records, key):

    counts = defaultdict(int)

    for record in records:
        value = record.get(key)
        if value is not None:
            counts[str(value)] += 1

    return dict(counts)


def group_by(records, *keys):

    groups = defaultdict(list)

    for record in records:
        groups[tuple(record.get(k) for k in keys)].append(record)

    return dict(groups)


def detection_times(events, membership, victim_key="node"):
    """E4: for each kill, when each surviving agent first saw the victim as
    suspect and dead; for each restart, when it saw it alive again (with a new
    incarnation) and routable (engine healthy)."""

    kills = [e for e in events if e["kind"] == "kill"]
    starts = [e for e in events if e["kind"] == "start"]
    rows = []

    for i, kill in enumerate(kills):
        victim = kill[victim_key]
        t_kill = kill["t"]
        t_next_kill = kills[i + 1]["t"] if i + 1 < len(kills) else float("inf")
        start = next((s for s in starts if s[victim_key] == victim and t_kill < s["t"] < t_next_kill), None)
        about = [m for m in membership if m["member"] == victim and m["observer"] != victim
                 and t_kill <= m["t"] < t_next_kill]
        observers = sorted({m["observer"] for m in about})
        before = [m for m in membership if m["member"] == victim and m["t"] < t_kill]
        old_incarnation = before[-1]["incarnation"] if before else None

        for observer in observers:
            seen = [m for m in about if m["observer"] == observer]
            first = lambda pred: next((m["t"] for m in seen if pred(m)), None)  # noqa: E731

            suspect_t = first(lambda m: m["status"] == "suspect")
            dead_t = first(lambda m: m["status"] == "dead")
            row = {
                "iteration": i,
                "victim": victim,
                "observer": observer,
                "suspect_s": suspect_t - t_kill if suspect_t else None,
                "dead_s": dead_t - t_kill if dead_t else None,
            }

            if start:
                after = [m for m in seen if m["t"] >= start["t"]]
                alive_t = next((m["t"] for m in after if m["status"] == "alive"
                                and m["incarnation"] != old_incarnation), None)
                healthy_t = next((m["t"] for m in after if m["status"] == "alive"
                                  and m["healthy"]), None)
                row["rejoin_s"] = alive_t - start["t"] if alive_t else None
                row["routable_s"] = healthy_t - start["t"] if healthy_t else None

            rows.append(row)

    return rows


def failure_window(records, kill_t, bucket_s=5.0, recovered_within=0.25):
    """E5: errors after a kill, and how long until latency is back to normal.

    Recovery: the first time bucket after the kill whose p50 latency is within
    `recovered_within` of the pre-kill p50 and which has no errors."""

    before = [r for r in records if r.get("sent_at", 0) < kill_t and r.get("status") == "ok"]
    after = [r for r in records if r.get("sent_at", 0) >= kill_t]
    failures = [r for r in after if r.get("status") != "ok"]
    baseline = percentile([r["latency_s"] for r in before], 50)

    out = {
        "baseline_p50_s": baseline,
        "errors_after_kill": len(failures),
        "requests_after_kill": len(after),
        "first_error_s": min(r["sent_at"] for r in failures) - kill_t if failures else None,
        "last_error_s": max(r["sent_at"] for r in failures) - kill_t if failures else None,
        "error_status_counts": count_by(failures, "status"),
        "recovered_s": None,
    }

    if baseline is None or not after:
        return out

    end = max(r["sent_at"] for r in after)
    t = kill_t
    last_error = kill_t + (out["last_error_s"] or 0)

    while t < end:
        bucket = [r for r in after if t <= r["sent_at"] < t + bucket_s]
        lat = percentile([r["latency_s"] for r in bucket if r.get("status") == "ok"], 50)
        clean = all(r.get("status") == "ok" for r in bucket)
        if bucket and clean and t >= last_error and lat is not None and lat <= baseline * (1 + recovered_within):
            out["recovered_s"] = t - kill_t
            break
        t += bucket_s

    return out


def timeline(records, start, bucket_s=5.0):
    """Per-bucket counts and latency, for timeline plots."""

    if not records:
        return []

    end = max(r.get("done_at") or r["sent_at"] for r in records)
    rows, t = [], start

    while t <= end:
        bucket = [r for r in records if t <= r["sent_at"] < t + bucket_s]
        ok = [r for r in bucket if r.get("status") == "ok"]
        rows.append(
            {
                "t": t - start,
                "sent": len(bucket),
                "ok": len(ok),
                "errors": len(bucket) - len(ok),
                "latency_p50_s": percentile([r["latency_s"] for r in ok], 50),
                "latency_p95_s": percentile([r["latency_s"] for r in ok], 95),
            }
        )
        t += bucket_s

    return rows
