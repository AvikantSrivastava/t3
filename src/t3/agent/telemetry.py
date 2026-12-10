from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

LATENCY_BUCKETS = (0.5, 1, 2, 4, 8, 15, 30, 60, 120, 240, 480, 900)


class Telemetry:
    """What this agent saw as a proxy. The names are used by the Grafana
    dashboard observability/grafana/dashboards/t3-cluster.json."""

    def __init__(self):

        self.registry = CollectorRegistry()

        self.requests = Counter(
            "t3_requests",
            "Finished requests; model_type and complexity are empty on an error",
            ["outcome", "model_type", "complexity"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "t3_request_latency_seconds",
            "Time to answer a request, as the proxy sees it",
            ["model_type"],
            buckets=LATENCY_BUCKETS,
            registry=self.registry,
        )
        self.hot_switches = Counter(
            "t3_hot_switches",
            "Answers moved to another worker after some tokens",
            ["from_node", "to_node", "kv_cache"],
            registry=self.registry,
        )
        self.survived = Counter(
            "t3_answers_survived",
            "Answers returned although their worker or proxy crashed",
            registry=self.registry,
        )
        self.proxy_switches = Counter(
            "t3_proxy_switches",
            "Answers taken over from a lost proxy: resumed, or restarted if no"
            " worker had them",
            ["answer"],
            registry=self.registry,
        )
        self.in_flight = Gauge(
            "t3_requests_in_flight",
            "Requests this agent is the proxy of",
            registry=self.registry,
        )

    def hot_switch(self, from_node, to_node, restored):

        self.hot_switches.labels(
            from_node, to_node, "restored" if restored else "recomputed"
        ).inc()

    def answered(self, result, seconds, survived):

        self.requests.labels("ok", result.model_type, result.complexity).inc()
        self.latency.labels(result.model_type).observe(seconds)

        if survived:
            self.survived.inc()
