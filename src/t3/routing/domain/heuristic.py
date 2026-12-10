import random

from t3.routing.domain.complexity import required_model_type
from t3.routing.domain.worker import is_routable, queue_length


class NoEligibleWorker(RuntimeError):
    pass


def select_worker(label, own_id, workers):

    model_type = required_model_type(label)

    candidates = [
        worker
        for worker in workers
        if worker["model_type"] == model_type and is_routable(worker, own_id)
    ]

    if not candidates:
        raise NoEligibleWorker("No eligible workers available")

    shortest = min(queue_length(worker) for worker in candidates)

    return random.choice([w for w in candidates if queue_length(w) == shortest])
