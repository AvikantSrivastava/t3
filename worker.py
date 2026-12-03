def create_worker(node_id, model_type, url):

    worker = {
        "id": node_id,
        "model_type": model_type,
        "url": url,
        "healthy": None,
        "processing": None,
        "deferred": None
    }

    return worker