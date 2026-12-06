"""Shared runtime state of one agent: its own worker and the gossiped fleet."""

import time
from threading import Event, Lock

from t3.agent.config import engine_address
from t3.routing.application.worker_metrics import (
    initialize_worker,
    update_worker_metrics
)


class AgentState:

    def __init__(self, config):

        self.config = config

        self.proxy_id = config.node_id

        self.worker = initialize_worker(
            config.node_id,
            config.model_type,
            config.url
        )

        self.gossip_workers = []

        self.lock = Lock()

        self.stop = Event()

    # Periodically update local worker metrics

    def refresh_metrics(self):

        while not self.stop.is_set():

            with self.lock:
                worker = self.worker.copy()

            worker = update_worker_metrics(worker)

            with self.lock:
                self.worker = worker

            self.stop.wait(self.config.metrics_interval)

    # Retrieve current local worker metadata

    def local_worker(self):

        with self.lock:
            worker = self.worker.copy()

        if not self.is_fresh(worker):

            worker["healthy"] = False

            worker["processing"] = None

            worker["deferred"] = None

        return worker

    # Check whether worker metrics are outdated

    def is_fresh(self, worker):

        observed_at = worker.get("observed_at")

        if observed_at is None:
            return False

        age = time.time() - observed_at

        return -2 <= age <= self.config.metrics_max_age

    # Receive updated gossip workers

    def replace_gossip_workers(self, gossip_workers):

        ids = set()

        for worker in gossip_workers:

            worker["url"] = engine_address(worker["url"])

            if worker["url"] not in self.config.allowed_engine_urls:
                raise ValueError("Worker URL is not configured")

            if worker["id"] in ids:
                raise ValueError("Duplicate worker ID")

            ids.add(worker["id"])

        with self.lock:
            self.gossip_workers = gossip_workers

    # Retrieve workers with fresh metrics

    def routing_snapshot(self):

        with self.lock:

            return [
                worker.copy()
                for worker in self.gossip_workers
                if self.is_fresh(worker)
            ]
