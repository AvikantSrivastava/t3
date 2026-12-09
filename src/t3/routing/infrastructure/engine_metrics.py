import math

import requests

PREFIX = "llamacpp:"


def collect_metrics(engine_url):

    response = requests.get(f"{engine_url}/metrics", timeout=3)

    response.raise_for_status()

    return parse_metrics(response.text)


def parse_metrics(text):

    engine = {}

    for line in text.splitlines():
        if not line.startswith(PREFIX):
            continue

        parts = line.split()

        try:
            value = float(parts[1])
        except IndexError, ValueError:
            continue

        # NaN/inf cannot be sent as JSON
        if math.isfinite(value):
            engine[parts[0].removeprefix(PREFIX)] = value

    if "requests_processing" not in engine or "requests_deferred" not in engine:
        raise ValueError("Required metrics are missing")

    return {
        "processing": int(engine["requests_processing"]),
        "deferred": int(engine["requests_deferred"]),
        "engine": engine,
    }
