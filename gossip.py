import logging
import random
import time
from threading import Lock

import requests

# SWIM-style gossip: each round, send our membership table to `fanout`
# random peers. A peer that doesn't answer is probed indirectly through
# other peers, then marked suspect, then dead after a timeout.
# The alive workers are handed to NodeState for routing.

logger = logging.getLogger(__name__)

RANK = {"alive": 0, "suspect": 1, "dead": 2}


class Gossip:

    def __init__(self, state):

        self.state = state
        self.config = state.config
        self.node_id = state.config.node_id

        # Start from the clock so a restarted node outranks its old entry
        self.incarnation = int(time.time())
        self.version = 0

        # node_id -> {incarnation, version, status, worker, suspect_since}
        self.members = {}

        # peer router URL -> node_id, learned from ping replies
        self.peer_ids = {}

        self.lock = Lock()

    def headers(self):

        return {"Authorization": "Bearer " + self.config.api_token}

    # Our view of the cluster, as sent to peers

    def table(self):

        own = self.state.local_worker()

        with self.lock:

            table = {
                node_id: {
                    "incarnation": m["incarnation"],
                    "version": m["version"],
                    "status": m["status"],
                    "worker": m["worker"]
                }
                for node_id, m in self.members.items()
            }

            table[self.node_id] = {
                "incarnation": self.incarnation,
                "version": self.version,
                "status": "alive",
                "worker": own
            }

        return table

    def set_status(self, node_id, member, status):

        if member["status"] != status:
            logger.info("Node %s is now %s", node_id, status)

        member["status"] = status

        if status == "suspect":
            member["suspect_since"] = time.time()

    # Combine a peer's table with ours

    def merge(self, table):

        with self.lock:

            for node_id, entry in table.items():

                if node_id == self.node_id:

                    # Someone suspects us: refute with a higher incarnation
                    if (entry["status"] != "alive"
                            and entry["incarnation"] >= self.incarnation):
                        self.incarnation = entry["incarnation"] + 1

                    continue

                current = self.members.get(node_id)

                # Newer incarnation replaces the entry outright
                if current is None or entry["incarnation"] > current["incarnation"]:

                    member = {
                        "incarnation": entry["incarnation"],
                        "version": entry["version"],
                        "status": "alive",
                        "worker": entry["worker"],
                        "suspect_since": None
                    }

                    self.set_status(node_id, member, entry["status"])
                    self.members[node_id] = member
                    continue

                if entry["incarnation"] < current["incarnation"]:
                    continue

                # Same incarnation: newest metrics, worst status
                if entry["version"] > current["version"]:
                    current["version"] = entry["version"]
                    current["worker"] = entry["worker"]

                if RANK[entry["status"]] > RANK[current["status"]]:
                    self.set_status(node_id, current, entry["status"])

    # Direct ping; the reply carries the peer's table

    def send_ping(self, url):

        try:

            response = requests.post(
                url + "/swim/ping",
                json={"members": self.table()},
                headers=self.headers(),
                timeout=self.config.ping_timeout
            )

            response.raise_for_status()

            reply = response.json()

            self.peer_ids[url] = reply["from"]

            self.merge(reply["members"])

            return True

        except (requests.RequestException, ValueError, KeyError):

            return False

    # Direct ping, then ask other peers to ping indirectly

    def probe(self, url):

        if self.send_ping(url):
            return True

        others = [p for p in self.config.peer_router_urls if p != url]

        helpers = random.sample(
            others,
            min(self.config.gossip_fanout, len(others))
        )

        for helper in helpers:

            try:

                response = requests.post(
                    helper + "/swim/ping-req",
                    json={"target": url},
                    headers=self.headers(),
                    timeout=2 * self.config.ping_timeout
                )

                if response.ok and response.json().get("ok"):
                    return True

            except (requests.RequestException, ValueError):
                pass

        return False

    def is_dead(self, url):

        with self.lock:
            member = self.members.get(self.peer_ids.get(url))
            return member is not None and member["status"] == "dead"

    def tick(self):

        with self.lock:
            self.version += 1

        peers = [
            p for p in self.config.peer_router_urls
            if not self.is_dead(p)
        ]

        for url in random.sample(peers, min(self.config.gossip_fanout, len(peers))):

            if self.probe(url):
                continue

            node_id = self.peer_ids.get(url)

            with self.lock:
                member = self.members.get(node_id)
                if member is not None and member["status"] == "alive":
                    self.set_status(node_id, member, "suspect")

        # Suspects that stayed silent too long are dead
        now = time.time()

        with self.lock:
            for node_id, member in self.members.items():
                if (member["status"] == "suspect"
                        and now - member["suspect_since"] > self.config.suspect_timeout):
                    self.set_status(node_id, member, "dead")

        self.publish()

    # Give the router the workers we believe are alive

    def publish(self):

        workers = [self.state.local_worker()]

        with self.lock:
            for member in self.members.values():
                if member["status"] == "alive":
                    workers.append(dict(member["worker"]))

        try:
            self.state.replace_gossip_workers(workers)
        except ValueError as exc:
            logger.warning("Gossip snapshot rejected: %s", exc)

    def run(self):

        while not self.state.stop.is_set():

            try:
                self.tick()
            except Exception:
                logger.exception("Gossip round failed")

            self.state.stop.wait(self.config.gossip_interval)
