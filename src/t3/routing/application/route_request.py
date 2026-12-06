"""Use case: classify a query, pick a worker, and return its answer."""

import logging

from t3.routing.domain.heuristic import select_worker
from t3.routing.infrastructure.complexity_classifier import classify_query
from t3.routing.infrastructure.inference_client import send_request

logger = logging.getLogger(__name__)


def route_request(
    text,
    proxy_id,
    gossip_workers,
    classify=classify_query,
    send=send_request
):

    label = classify(text)

    logger.info("Query complexity: %s", label)

    selected_worker = select_worker(label, proxy_id, gossip_workers)

    logger.info(
        "Selected worker %s (%s)",
        selected_worker["id"],
        selected_worker["model_type"]
    )

    return send(text, selected_worker)
