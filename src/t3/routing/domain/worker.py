"""The worker: one llama.cpp engine and its last observed load."""


def create_worker(node_id, model_type, url):

    return {
        "id": node_id,
        "model_type": model_type,
        "url": url,
        "healthy": None,
        "processing": None,
        "deferred": None,
        "observed_at": None,
    }
