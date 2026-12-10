import logging
import time

from t3.routing.domain.worker import without_metrics
from t3.routing.infrastructure.engine_metrics import MetricsUnavailable, collect_metrics

logger = logging.getLogger(__name__)


def update_worker_metrics(worker, engine_url):

    try:
        metrics = collect_metrics(engine_url)

    except MetricsUnavailable:
        logger.warning(f"Metrics unavailable for {worker['id']}")
        updated = without_metrics(worker)

    else:
        updated = {
            **worker,
            "healthy": True,
            "processing": metrics["processing"],
            "deferred": metrics["deferred"],
            "engine_metrics": metrics["engine"],
        }

    updated["observed_at"] = time.time()

    return updated
