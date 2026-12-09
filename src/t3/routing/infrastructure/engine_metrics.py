import math

import requests

PREFIX = "llamacpp:"


class MetricsUnavailable(RuntimeError):
    pass


def collect_metrics(engine_url):

    try:
        response = requests.get(f"{engine_url}/metrics", timeout=3)
        response.raise_for_status()
        return parse_metrics(response.text)

    except (requests.RequestException, ValueError) as exc:
        raise MetricsUnavailable(f"No metrics from {engine_url}") from exc


def parse_metrics(text):

    metrics = {}

    for line in text.splitlines():
        if not line.startswith(PREFIX):
            continue

        fields = line.split()

        try:
            value = float(fields[1])
        except IndexError, ValueError:
            continue

        if math.isfinite(value):
            metrics[fields[0].removeprefix(PREFIX)] = value

    if "requests_processing" not in metrics or "requests_deferred" not in metrics:
        raise ValueError("Required metrics are missing")

    return {
        "processing": int(metrics["requests_processing"]),
        "deferred": int(metrics["requests_deferred"]),
        "engine": metrics,
    }
