"""SWIM membership: this node's view of which peers are alive, suspect or dead.

Rules:
- A newer incarnation replaces an entry outright.
- Within one incarnation the newest version wins for metrics and the worst
  status wins for liveness.
- A node that hears it is suspected refutes by raising its own incarnation.
"""

import logging
import time
from threading import Lock

logger = logging.getLogger(__name__)

ALIVE = "alive"
SUSPECT = "suspect"
DEAD = "dead"

RANK = {ALIVE: 0, SUSPECT: 1, DEAD: 2}


class Membership:
    def __init__(self, node_id, incarnation=None):

        self.node_id = node_id

        # Start from the clock so a restarted node outranks its old entry
        self.incarnation = int(time.time()) if incarnation is None else incarnation
        self.version = 0

        # node_id -> {incarnation, version, status, worker, suspect_since}
        self.members = {}

        # peer router URL -> node_id, learned from ping replies
        self.peer_ids = {}

        self.lock = Lock()

    # Our view of the cluster, as sent to peers

    def table(self, own_worker):

        with self.lock:
            table = {
                node_id: {
                    "incarnation": m["incarnation"],
                    "version": m["version"],
                    "status": m["status"],
                    "worker": m["worker"],
                }
                for node_id, m in self.members.items()
            }

            table[self.node_id] = {
                "incarnation": self.incarnation,
                "version": self.version,
                "status": ALIVE,
                "worker": own_worker,
            }

        return table

    def _set_status(self, node_id, member, status, now=None):

        if member["status"] != status:
            logger.info("Node %s is now %s", node_id, status)

        member["status"] = status

        if status == SUSPECT:
            member["suspect_since"] = time.time() if now is None else now

    # Combine a peer's table with ours

    def merge(self, table):

        with self.lock:
            for node_id, entry in table.items():
                if node_id == self.node_id:
                    # Someone suspects us: refute with a higher incarnation
                    if (
                        entry["status"] != ALIVE
                        and entry["incarnation"] >= self.incarnation
                    ):
                        self.incarnation = entry["incarnation"] + 1

                    continue

                current = self.members.get(node_id)

                if current is None or entry["incarnation"] > current["incarnation"]:
                    member = {
                        "incarnation": entry["incarnation"],
                        "version": entry["version"],
                        "status": ALIVE,
                        "worker": entry["worker"],
                        "suspect_since": None,
                    }

                    self._set_status(node_id, member, entry["status"])
                    self.members[node_id] = member
                    continue

                if entry["incarnation"] < current["incarnation"]:
                    continue

                if entry["version"] > current["version"]:
                    current["version"] = entry["version"]
                    current["worker"] = entry["worker"]

                if RANK[entry["status"]] > RANK[current["status"]]:
                    self._set_status(node_id, current, entry["status"])

    def record_peer(self, url, node_id):

        with self.lock:
            self.peer_ids[url] = node_id

    def is_dead(self, url):

        with self.lock:
            member = self.members.get(self.peer_ids.get(url))
            return member is not None and member["status"] == DEAD

    def start_round(self):

        with self.lock:
            self.version += 1

    def suspect(self, url):

        with self.lock:
            node_id = self.peer_ids.get(url)
            member = self.members.get(node_id)
            if member is not None and member["status"] == ALIVE:
                self._set_status(node_id, member, SUSPECT)

    # Suspects that stayed silent too long are dead

    def expire_suspects(self, timeout, now=None):

        now = time.time() if now is None else now

        with self.lock:
            for node_id, member in self.members.items():
                if (
                    member["status"] == SUSPECT
                    and now - member["suspect_since"] > timeout
                ):
                    self._set_status(node_id, member, DEAD)

    def alive_workers(self):

        with self.lock:
            return [
                dict(member["worker"])
                for member in self.members.values()
                if member["status"] == ALIVE
            ]
