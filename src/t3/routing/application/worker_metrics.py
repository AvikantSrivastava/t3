import logging
import time

import requests

from t3.routing.domain.worker import create_worker
from t3.routing.infrastructure.engine_metrics import collect_metrics

logger = logging.getLogger(__name__)


def initialize_worker(node_id, model_type, url):

    return create_worker(node_id, model_type, url)


def update_worker_metrics(worker):

    worker = worker.copy()

    try:
        metrics = collect_metrics(worker["url"])

        worker["processing"] = metrics["processing"]

        worker["deferred"] = metrics["deferred"]

        worker["engine_metrics"] = metrics["engine"]

        worker["healthy"] = True

    except requests.RequestException, ValueError:
        logger.warning(f"Metrics unavailable for {worker['id']}")

        worker["processing"] = None

        worker["deferred"] = None

        worker["engine_metrics"] = None

        worker["healthy"] = False

    worker["observed_at"] = time.time()

    return worker
