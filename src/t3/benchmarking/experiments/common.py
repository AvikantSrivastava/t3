"""What every experiment shares: open a run, mark it live, close it, export
Prometheus data for its window."""

import logging
import time
from contextlib import contextmanager
from pathlib import Path

from t3.benchmarking.collect import export_prometheus
from t3.benchmarking.live import LIVE
from t3.benchmarking.results import Run
from t3.benchmarking.workload import load_items

logger = logging.getLogger(__name__)


@contextmanager
def experiment_run(cluster, name, params, tag=None, linger=15):

    LIVE.serve(cluster.live_port)

    # Create the series at 0 so the first kill is a visible change on the dashboard
    for node in cluster.nodes:
        for kind in ("kill", "start", "step"):
            LIVE.events.labels(kind, node.id)
    LIVE.events.labels("step", "")

    run = Run(cluster.results_dir, name, cluster, params, tag)
    LIVE.run_active.labels(name, run.id).set(1)
    run.event("run_start")
    logger.info(f"Run {run.id} -> {run.dir}")
    status = "ok"

    try:
        yield run
    except BaseException as exc:
        status = f"aborted: {type(exc).__name__}"
        raise
    finally:
        end = time.time()
        run.event("run_end", status=status)
        LIVE.run_active.labels(name, run.id).set(0)
        series = export_prometheus(run, cluster.prometheus, run.started_at - 30, end + 5)
        run.finish(status=status, prometheus_series=series)
        logger.info(f"Run {run.id} finished ({status}); results in {run.dir}")

        if linger and status == "ok":
            # Let Prometheus scrape the final values before the process exits
            time.sleep(linger)


def workload_path(cluster, name):

    return Path(cluster.results_dir) / "workload" / name


def load_pool(cluster, path=None):

    path = Path(path) if path else workload_path(cluster, "pool.jsonl")

    if not path.exists():
        raise SystemExit(f"No prompt pool at {path}; run `bench workload pool` first")

    return load_items(path)


def load_fixed(cluster, length, directory=None):

    directory = Path(directory) if directory else workload_path(cluster, "")
    path = directory / f"fixed-{length}.jsonl"

    if not path.exists():
        raise SystemExit(f"No {path}; run `bench workload fixed --lengths {length}` first")

    return load_items(path)


def step(run, **fields):

    LIVE.events.labels("step", fields.get("node", "")).inc()
    return run.event("step", **fields)
