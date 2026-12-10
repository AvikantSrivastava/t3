"""Load generators.

open_loop:   requests arrive on a Poisson schedule whether or not earlier ones
             finished. Use it for serving experiments: a closed loop hides
             queueing and understates tail latency.
closed_loop: a fixed number of requests in flight. Use it for engine curves
             (latency vs. concurrency).

`send(item, fields)` performs one request and returns its record; `fields`
are merged into the record (experiment, step, prompt id...).
"""

import itertools
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from t3.benchmarking.live import LIVE


class Recorder:
    def __init__(self, run):

        self.run = run
        self.lock = threading.Lock()
        self.inflight = 0
        self.counter = itertools.count()

    def started(self):

        with self.lock:
            self.inflight += 1
            LIVE.inflight.labels(self.run.experiment).set(self.inflight)

    def finished(self, record):

        with self.lock:
            self.inflight -= 1
            LIVE.inflight.labels(self.run.experiment).set(self.inflight)

        record.setdefault("experiment", self.run.experiment)
        record.setdefault("run_id", self.run.id)
        record["seq"] = next(self.counter)
        self.run.requests.write(record)
        LIVE.observe(record)
        return record


def poisson_offsets(rate, duration, rng):
    """Send times in [0, duration) for a Poisson process of `rate` per second."""

    offsets, t = [], 0.0

    while True:
        t += rng.expovariate(rate)
        if t >= duration:
            return offsets
        offsets.append(t)


def _call(send, recorder, item, fields):

    recorder.started()
    sent_at = time.time()

    try:
        record = send(item, dict(fields))
    except Exception as exc:  # a harness bug must not kill the whole run
        record = {**fields, "sent_at": sent_at, "done_at": time.time(), "status": "error",
                  "error": f"harness: {type(exc).__name__}: {exc}"}

    return recorder.finished(record)


def open_loop(send, items, *, rate, duration, recorder, fields=None, seed=0,
              max_workers=512, drain_timeout=600):
    """Poisson arrivals at `rate` for `duration` seconds; waits for stragglers."""

    rng = random.Random(seed)
    offsets = poisson_offsets(rate, duration, rng)
    fields = fields or {}
    futures = []
    items = iter(items)
    start = time.perf_counter()
    wall_start = time.time()

    with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="open-loop") as pool:
        for offset in offsets:
            delay = offset - (time.perf_counter() - start)
            if delay > 0:
                time.sleep(delay)

            item = next(items)
            lag = (time.perf_counter() - start) - offset
            per_request = {
                **fields,
                "prompt_id": item.get("id"),
                "scheduled_at": wall_start + offset,
                "schedule_lag_s": lag,
            }
            futures.append(pool.submit(_call, send, recorder, item, per_request))

        deadline = time.perf_counter() + drain_timeout
        records = []

        for future in futures:
            remaining = max(deadline - time.perf_counter(), 0)
            try:
                records.append(future.result(timeout=remaining))
            except TimeoutError:
                pass

    return records


def closed_loop(send, items, *, concurrency, requests, recorder, fields=None):
    """`concurrency` workers, each sending its next request when the last returns."""

    fields = fields or {}
    items = iter(items)
    lock = threading.Lock()
    remaining = [requests]
    records = []

    def take():

        with lock:
            if remaining[0] <= 0:
                return None
            remaining[0] -= 1
            return next(items)

    def worker():

        while (item := take()) is not None:
            record = _call(send, recorder, item, {**fields, "prompt_id": item.get("id")})
            with lock:
                records.append(record)

    threads = [
        threading.Thread(target=worker, name=f"closed-loop-{i}", daemon=True)
        for i in range(concurrency)
    ]

    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    return records


def cycle_items(items, seed=0, shuffle=True):
    """Endless stream over a prompt list, reshuffled each pass."""

    items = list(items)

    if not items:
        raise SystemExit("No prompts to send")

    rng = random.Random(seed)

    while True:
        order = items[:]
        if shuffle:
            rng.shuffle(order)
        yield from order
