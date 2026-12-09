def create_worker(node_id, model_type, url, agent_url=None):

    return {
        "id": node_id,
        "model_type": model_type,
        "url": url,
        "agent_url": agent_url,
        "healthy": None,
        "processing": None,
        "deferred": None,
        "engine_metrics": None,
        "observed_at": None,
    }


def without_metrics(worker):

    return {
        **worker,
        "healthy": False,
        "processing": None,
        "deferred": None,
        "engine_metrics": None,
    }


def is_routable(worker, own_id):

    return (
        worker["id"] != own_id
        and worker["healthy"]
        and worker["processing"] is not None
        and worker["deferred"] is not None
    )


def queue_length(worker):

    return worker["processing"] + worker["deferred"]
