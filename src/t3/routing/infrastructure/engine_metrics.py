import requests


def collect_metrics(engine_url):

    response = requests.get(f"{engine_url}/metrics", timeout=3)

    response.raise_for_status()

    metrics = {}

    for line in response.text.splitlines():
        if line.startswith("llamacpp:requests_processing "):
            values = line.split()
            metrics["processing"] = int(float(values[1]))

        elif line.startswith("llamacpp:requests_deferred "):
            values = line.split()
            metrics["deferred"] = int(float(values[1]))

    if "processing" not in metrics or "deferred" not in metrics:
        raise ValueError("Required metrics are missing")

    return metrics
