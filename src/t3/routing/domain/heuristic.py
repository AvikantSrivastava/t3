from t3.routing.domain.complexity import required_model_type


class NoEligibleWorker(RuntimeError):
    pass


def select_worker(label, proxy_id, gossip_workers):

    model_type = required_model_type(label)

    candidates = []

    for worker in gossip_workers:
        if worker["id"] == proxy_id:
            continue

        if not worker["healthy"]:
            continue

        if worker["model_type"] != model_type:
            continue

        if worker["processing"] is None or worker["deferred"] is None:
            continue

        candidates.append(worker)

    if not candidates:
        raise NoEligibleWorker("No eligible workers available")

    return min(candidates, key=lambda worker: worker["processing"] + worker["deferred"])
