"""Fault injection through the container CLI (docker or podman).

Killing a node's container takes down its engine and its agent together, the
way a pod or machine failure would.
"""

import logging
import subprocess
import time

import requests

from t3.benchmarking.clients import get_json
from t3.benchmarking.live import LIVE

logger = logging.getLogger(__name__)


class Containers:
    def __init__(self, runtime="docker", run=None):

        self.runtime = runtime
        self.run = run

    def _cli(self, *args, timeout=60):

        result = subprocess.run(
            [self.runtime, *args], capture_output=True, text=True, timeout=timeout
        )

        if result.returncode != 0:
            raise RuntimeError(f"{self.runtime} {' '.join(args)}: {result.stderr.strip()}")

        return result.stdout.strip()

    def _event(self, kind, node):

        LIVE.events.labels(kind, node.id).inc()

        if self.run:
            return self.run.event(kind, node=node.id, container=node.container)

        return {"t": time.time(), "kind": kind, "node": node.id}

    def kill(self, node):

        self._require(node)
        before = time.time()
        self._cli("kill", node.container)
        event = self._event("kill", node)
        event["cli_s"] = time.time() - before
        logger.info(f"Killed {node.id} ({node.container})")
        return event

    def start(self, node):

        self._require(node)
        self._cli("start", node.container)
        logger.info(f"Started {node.id} ({node.container})")
        return self._event("start", node)

    def is_running(self, node):

        self._require(node)
        state = self._cli("inspect", "-f", "{{.State.Running}}", node.container)
        return state.strip().lower() == "true"

    @staticmethod
    def _require(node):

        if not node.container:
            raise SystemExit(f"{node.id} has no container name in the cluster config")


def wait_for(predicate, timeout, interval=0.2):

    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)

    return False


def agent_up(node):

    try:
        get_json(f"{node.agent}/swim/members", timeout=1)
        return True
    except (requests.RequestException, ValueError):
        return False


def engine_healthy(node):

    try:
        return requests.get(f"{node.engine}/health", timeout=2).ok
    except requests.RequestException:
        return False
