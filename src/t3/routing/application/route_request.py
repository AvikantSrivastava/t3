import logging
from dataclasses import dataclass

from t3.routing.domain.heuristic import select_worker

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RouteResult:
    answer: str
    complexity: str
    worker: str
    model_type: str


def route_request(text, own_id, workers, classify, send):

    label = classify(text)

    worker = select_worker(label, own_id, workers)

    logger.info(
        f"Query complexity {label} -> worker {worker['id']} ({worker['model_type']})"
    )

    return RouteResult(
        answer=send(text, worker),
        complexity=label.upper(),
        worker=worker["id"],
        model_type=worker["model_type"],
    )
