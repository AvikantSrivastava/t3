import logging
import time
import requests

from worker import create_worker
from metrics_collector import collect_metrics
#context: This file is responsible for managing worker nodes, including their 
# initialization and metrics updates. 
# It uses the create_worker function to create worker instances and the collect_metrics 
# function to gather metrics from the workers.

logger = logging.getLogger(__name__)


def initialize_worker(node_id, model_type, url):

    return create_worker(node_id, model_type, url)


def update_worker_metrics(worker):

    worker = worker.copy()

    try:

        metrics = collect_metrics(worker["url"])

        worker["processing"] = metrics["processing"]

        worker["deferred"] = metrics["deferred"]

        worker["healthy"] = True

    except (requests.RequestException, ValueError):

        logger.warning(
            "Metrics unavailable for %s", worker["id"]
        )

        worker["processing"] = None

        worker["deferred"] = None

        worker["healthy"] = False

    worker["observed_at"] = time.time()

    return worker