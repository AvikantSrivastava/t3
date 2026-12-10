"""Collectors that run beside an experiment.

MembershipPoller  polls every agent's /swim/members at a fixed interval (100 ms
                  by default) and logs each change in what one agent thinks of
                  another. It also feeds the live dashboard. Prometheus can't
                  sample this fast, so the harness does it itself.
export_prometheus pulls the run's time window back out of Prometheus (engine
                  queues, tokens/s, GPU, containers) and saves it with the run.
"""

import json
import logging
import threading
import time

import requests

from t3.benchmarking.clients import get_json
from t3.benchmarking.live import LIVE, MEMBER_STATUS

logger = logging.getLogger(__name__)


class MembershipPoller:
    def __init__(self, run, nodes, interval=0.1, timeout=0.5):

        self.run = run
        self.nodes = nodes
        self.interval = interval
        self.timeout = timeout
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.state = {}  # (observer, member) -> (status, incarnation, healthy)
        self.threads = []

    def start(self):

        for node in self.nodes:
            thread = threading.Thread(
                target=self._poll, args=(node,), name=f"members-{node.id}", daemon=True
            )
            thread.start()
            self.threads.append(thread)

        return self

    def stop(self):

        self.stop_event.set()

        for thread in self.threads:
            thread.join(timeout=2)

    def __enter__(self):

        return self.start()

    def __exit__(self, *exc):

        self.stop()

    def view(self, observer):
        """{member: status} as `observer` last reported it."""

        with self.lock:
            return {m: s[0] for (o, m), s in self.state.items() if o == observer}

    def _poll(self, node):

        while not self.stop_event.is_set():
            t = time.time()

            try:
                body = get_json(f"{node.agent}/swim/members", timeout=self.timeout)
                members = body.get("members") or {}
                seen = {
                    member: (
                        entry.get("status"),
                        entry.get("incarnation"),
                        (entry.get("worker") or {}).get("healthy"),
                    )
                    for member, entry in members.items()
                }
            except (requests.RequestException, ValueError, AttributeError):
                seen = {node.id: ("unreachable", None, None)}

            self._record(node.id, seen, t)
            self.stop_event.wait(self.interval)

    def _record(self, observer, seen, t):

        changes = []

        with self.lock:
            for member, current in seen.items():
                key = (observer, member)
                if self.state.get(key) != current:
                    previous = self.state.get(key)
                    self.state[key] = current
                    changes.append((member, previous, current))

        for member, previous, (status, incarnation, healthy) in changes:
            self.run.membership.write(
                {
                    "t": t,
                    "observer": observer,
                    "member": member,
                    "status": status,
                    "incarnation": incarnation,
                    "healthy": healthy,
                    "previous": previous[0] if previous else None,
                }
            )
            LIVE.member_status.labels(observer, member).set(
                MEMBER_STATUS.get(status, MEMBER_STATUS["unknown"])
            )


# Named PromQL queries saved with every run. Missing series (an older llama.cpp,
# no GPU exporter) come back empty, which is fine.
PROMETHEUS_QUERIES = {
    "engine_requests_processing": "llamacpp:requests_processing",
    "engine_requests_deferred": "llamacpp:requests_deferred",
    "engine_prompt_tokens_per_s": "rate(llamacpp:prompt_tokens_total[10s])",
    "engine_output_tokens_per_s": "rate(llamacpp:tokens_predicted_total[10s])",
    "engine_kv_cache_usage_ratio": "llamacpp:kv_cache_usage_ratio",
    "gpu_busy_percent": "node_drm_gpu_busy_percent",
    "gpu_vram_used_bytes": "node_drm_memory_vram_used_bytes",
    "gpu_vram_size_bytes": "node_drm_memory_vram_size_bytes",
    "gpu_power_watts": 'node_hwmon_power_average_watt{chip=~".*amdgpu.*|.*card.*"}',
    "gpu_temp_celsius": 'node_hwmon_temp_celsius{chip=~".*amdgpu.*|.*card.*"}',
    "host_cpu_busy_ratio": '1 - avg(rate(node_cpu_seconds_total{mode="idle"}[10s]))',
    "host_memory_used_bytes": "node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes",
    "container_cpu_cores": 'sum by (name) (rate(container_cpu_usage_seconds_total{name!=""}[10s]))',
    "container_memory_bytes": 'sum by (name) (container_memory_working_set_bytes{name!=""})',
}


def export_prometheus(run, prometheus_url, start, end, step=1.0):
    """Save every query's series for [start, end] to metrics.jsonl."""

    if not prometheus_url:
        return 0

    saved = 0
    path = run.dir / "metrics.jsonl"

    with path.open("w") as out:
        for name, query in PROMETHEUS_QUERIES.items():
            try:
                response = requests.get(
                    f"{prometheus_url}/api/v1/query_range",
                    params={"query": query, "start": start, "end": end, "step": step},
                    timeout=30,
                )
                response.raise_for_status()
                series = response.json()["data"]["result"]
            except (requests.RequestException, ValueError, KeyError) as exc:
                logger.warning(f"Prometheus export of {name} failed: {exc}")
                if saved == 0 and isinstance(exc, requests.ConnectionError):
                    logger.warning("Prometheus unreachable; skipping the metrics export")
                    return 0
                continue

            for s in series:
                out.write(
                    json.dumps(
                        {
                            "name": name,
                            "labels": s.get("metric", {}),
                            "values": [[float(t), float(v)] for t, v in s.get("values", [])],
                        }
                    )
                    + "\n"
                )
                saved += 1

    return saved
