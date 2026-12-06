import requests
# responsible for collecting metrics from the llama.cpp engine.
#llama.cpp internally maintains these two metrics and 
#exposes them through its /metrics endpoint.
def collect_metrics(engine_url):

    response = requests.get(
        engine_url + "/metrics",
        timeout=3
    )

    response.raise_for_status()

    metrics = {}

    for line in response.text.splitlines():

        if line.startswith("llamacpp:requests_processing "):

            values = line.split()
            #llama server returns something like 
            # llamacpp:requests_processing 2
            # we are interested in the second part of the string 
            # which is the number of requests currently being processed
            metrics["processing"] = int(float(values[1]))

        elif line.startswith("llamacpp:requests_deferred "):

            values = line.split()
            metrics["deferred"] = int(float(values[1]))

    if "processing" not in metrics or "deferred" not in metrics:
        raise ValueError("Required metrics are missing")

    return metrics