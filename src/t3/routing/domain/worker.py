def create_worker(node_id, model_type, url):

    return {
        "id": node_id,
        "model_type": model_type,
        "url": url,
        "healthy": None,
        "processing": None,
        "deferred": None,
        "engine_metrics": None,
        "observed_at": None,
    }
