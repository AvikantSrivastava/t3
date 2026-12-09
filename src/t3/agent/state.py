import logging
import time
from threading import Event, Lock

from t3.agent.config import engine_address
from t3.routing.application.worker_metrics import (
    initialize_worker,
    update_worker_metrics,
)

logger = logging.getLogger(__name__)


class AgentState:
    def __init__(self, config):

        self.config = config

        self.proxy_id = config.node_id

        self.worker = initialize_worker(config.node_id, config.model_type, config.url)

        self.gossip_workers = []

        self.lock = Lock()

        self.stop = Event()

    def refresh_metrics(self):

        while not self.stop.is_set():
            with self.lock:
                worker = self.worker.copy()

            worker = update_worker_metrics(worker)

            with self.lock:
                self.worker = worker

            self.stop.wait(self.config.metrics_interval)

    def local_worker(self):

        with self.lock:
            worker = self.worker.copy()

        if not self.is_fresh(worker):
            worker["healthy"] = False

            worker["processing"] = None

            worker["deferred"] = None

            worker["engine_metrics"] = None

        return worker

    def is_fresh(self, worker):

        observed_at = worker.get("observed_at")

        if observed_at is None:
            return False

        age = time.time() - observed_at

        return -2 <= age <= self.config.metrics_max_age

    def replace_gossip_workers(self, gossip_workers):

        ids = set()
        allowed = []

        for worker in gossip_workers:
            worker["url"] = engine_address(worker["url"])

            # Skip, not reject: one unlisted node must not block routing to the rest
            if worker["url"] not in self.config.allowed_engine_urls:
                logger.warning(
                    f"Not routing to {worker['id']}:"
                    f" {worker['url']} is not in ALLOWED_ENGINE_URLS"
                )
                continue

            if worker["id"] in ids:
                raise ValueError("Duplicate worker ID")

            ids.add(worker["id"])
            allowed.append(worker)

        with self.lock:
            self.gossip_workers = allowed

    def routing_snapshot(self):

        with self.lock:
            return [
                worker.copy() for worker in self.gossip_workers if self.is_fresh(worker)
            ]
