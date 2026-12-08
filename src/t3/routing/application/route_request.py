import logging
from dataclasses import dataclass

from t3.routing.domain.heuristic import select_worker
from t3.routing.infrastructure.complexity_classifier import classify_query
from t3.routing.infrastructure.inference_client import send_request

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RouteResult:
    answer: str
    complexity: str
    worker: str
    model_type: str


def route_request(
    text, proxy_id, gossip_workers, classify=classify_query, send=send_request
):

    label = classify(text)

    selected_worker = select_worker(label, proxy_id, gossip_workers)

    logger.info(
        f"Query complexity {label} -> worker {selected_worker['id']}"
        f" ({selected_worker['model_type']})"
    )

    return RouteResult(
        answer=send(text, selected_worker),
        complexity=label.upper(),
        worker=selected_worker["id"],
        model_type=selected_worker["model_type"],
    )
