"""Live metrics the harness publishes for Prometheus, so Grafana can show a
benchmark as it runs. Names are the contract with the demo dashboard
(observability/grafana/dashboards/mission-control.json): change both together.

Exact numbers for the write-up come from requests.jsonl, not from these.
"""

import logging

logger = logging.getLogger(__name__)

LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8, 15, 30, 60, 120, 300)
TTFT_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8, 15, 30, 60)

MEMBER_STATUS = {"alive": 0, "suspect": 1, "dead": 2, "unknown": 3}


class _Null:
    """Stands in for every metric when prometheus_client is missing."""

    def labels(self, *args, **kwargs):
        return self

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class LiveMetrics:
    def __init__(self):

        try:
            from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram
        except ImportError:
            logger.warning("prometheus_client missing: no live metrics (uv sync --extra bench)")
            null = _Null()
            self.registry = None
            for name in (
                "requests", "latency", "ttft", "output_tokens", "inflight",
                "offered_rate", "concurrency", "run_active", "events",
                "member_status", "routed",
            ):
                setattr(self, name, null)
            return

        r = self.registry = CollectorRegistry()

        self.requests = Counter(
            "t3_bench_requests", "Requests finished, by outcome",
            ["experiment", "target", "status"], registry=r,
        )
        self.latency = Histogram(
            "t3_bench_request_latency_seconds", "End-to-end latency seen by the client",
            ["experiment", "target"], buckets=LATENCY_BUCKETS, registry=r,
        )
        self.ttft = Histogram(
            "t3_bench_ttft_seconds", "Time to first token (streaming requests)",
            ["experiment", "target"], buckets=TTFT_BUCKETS, registry=r,
        )
        self.output_tokens = Counter(
            "t3_bench_output_tokens", "Output tokens received",
            ["experiment", "target"], registry=r,
        )
        self.inflight = Gauge(
            "t3_bench_inflight", "Requests sent and not yet answered",
            ["experiment"], registry=r,
        )
        self.offered_rate = Gauge(
            "t3_bench_offered_rate", "Open-loop arrival rate, requests per second",
            ["experiment"], registry=r,
        )
        self.concurrency = Gauge(
            "t3_bench_concurrency", "Closed-loop concurrency",
            ["experiment"], registry=r,
        )
        self.run_active = Gauge(
            "t3_bench_run_active", "1 while a run is in progress",
            ["experiment", "run_id"], registry=r,
        )
        self.events = Counter(
            "t3_bench_events", "Harness actions: kill, restart, step",
            ["kind", "node"], registry=r,
        )
        self.member_status = Gauge(
            "t3_bench_member_status",
            "Status of member as seen by observer: 0 alive, 1 suspect, 2 dead, 3 unknown",
            ["observer", "member"], registry=r,
        )
        self.routed = Counter(
            "t3_bench_routed", "Gateway answers by the worker that served them",
            ["worker", "model_type", "complexity"], registry=r,
        )

    def serve(self, port):

        if self.registry is None:
            return False

        from prometheus_client import start_http_server

        try:
            start_http_server(port, registry=self.registry)
        except OSError as exc:
            logger.warning(f"Live metrics not served on :{port}: {exc}")
            return False

        logger.info(f"Live metrics on http://0.0.0.0:{port}/metrics")
        return True

    def observe(self, record):

        experiment = record.get("experiment", "")
        target = record.get("target", "")

        self.requests.labels(experiment, target, record.get("status", "")).inc()

        if record.get("status") != "ok":
            return

        if record.get("latency_s") is not None:
            self.latency.labels(experiment, target).observe(record["latency_s"])

        if record.get("ttft_s") is not None:
            self.ttft.labels(experiment, target).observe(record["ttft_s"])

        if record.get("output_tokens"):
            self.output_tokens.labels(experiment, target).inc(record["output_tokens"])

        if record.get("worker"):
            self.routed.labels(
                record["worker"], record.get("model_type") or "", record.get("complexity") or ""
            ).inc()


LIVE = LiveMetrics()
