import logging
import time
from threading import Event, Lock

from t3.agent.config import http_origin
from t3.routing.application.worker_metrics import update_worker_metrics
from t3.routing.domain.worker import create_worker, without_metrics

logger = logging.getLogger(__name__)

CLOCK_SKEW_TOLERANCE_SECONDS = 2


class AgentState:
    def __init__(self, config):

        self.config = config
        self.node_id = config.node_id
        self.worker = create_worker(
            config.node_id, config.model_type, config.engine_url, config.advertise_url
        )
        self.gossip_workers = []
        self.lock = Lock()
        self.stop = Event()

    def refresh_metrics(self):

        while not self.stop.is_set():
            with self.lock:
                worker = self.worker

            updated = update_worker_metrics(worker)

            with self.lock:
                self.worker = updated

            self.stop.wait(self.config.metrics_interval)

    def local_worker(self):

        with self.lock:
            worker = self.worker.copy()

        return worker if self.is_fresh(worker) else without_metrics(worker)

    def is_fresh(self, worker):

        observed_at = worker.get("observed_at")

        if observed_at is None:
            return False

        age = time.time() - observed_at

        return -CLOCK_SKEW_TOLERANCE_SECONDS <= age <= self.config.metrics_max_age

    def replace_gossip_workers(self, gossip_workers):

        seen_ids = set()
        allowed_workers = []

        for worker in gossip_workers:
            worker["url"] = http_origin(worker["url"])

            if worker["url"] not in self.config.allowed_engine_urls:
                logger.warning(
                    f"Not routing to {worker['id']}:"
                    f" {worker['url']} is not in ALLOWED_ENGINE_URLS"
                )
                continue

            if worker["id"] in seen_ids:
                raise ValueError("Duplicate worker ID")

            if worker.get("agent_url") not in self.config.peer_router_urls:
                worker["agent_url"] = None

            seen_ids.add(worker["id"])
            allowed_workers.append(worker)

        with self.lock:
            self.gossip_workers = allowed_workers

    def fresh_workers(self):

        with self.lock:
            return [
                worker.copy() for worker in self.gossip_workers if self.is_fresh(worker)
            ]
