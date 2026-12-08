import logging
import time
from threading import Lock

logger = logging.getLogger(__name__)

ALIVE = "alive"
SUSPECT = "suspect"
DEAD = "dead"

RANK = {ALIVE: 0, SUSPECT: 1, DEAD: 2}


class Membership:
    def __init__(self, node_id, incarnation=None, router_url=None):

        self.node_id = node_id

        # Advertised to peers so they can reach us without configuration
        self.router_url = router_url

        # A restarted node must outrank its old entry
        self.incarnation = int(time.time()) if incarnation is None else incarnation
        self.version = 0

        self.members = {}

        self.peer_ids = {}

        self.lock = Lock()

    def table(self, own_worker):

        with self.lock:
            table = {
                node_id: {
                    "incarnation": m["incarnation"],
                    "version": m["version"],
                    "status": m["status"],
                    "worker": m["worker"],
                    "router_url": m["router_url"],
                }
                for node_id, m in self.members.items()
            }

            table[self.node_id] = {
                "incarnation": self.incarnation,
                "version": self.version,
                "status": ALIVE,
                "worker": own_worker,
                "router_url": self.router_url,
            }

        return table

    def _set_status(self, node_id, member, status, now=None, via=None):

        if member["status"] != status:
            if via:
                logger.info(f"{node_id} is now {status.upper()} (via {via})")
            else:
                logger.info(f"{node_id} is now {status.upper()}")

        member["status"] = status

        if status == SUSPECT:
            member["suspect_since"] = time.time() if now is None else now

    def merge(self, table, source=None):

        with self.lock:
            for node_id, entry in table.items():
                if node_id == self.node_id:
                    # Refute suspicion of ourselves
                    if (
                        entry["status"] != ALIVE
                        and entry["incarnation"] >= self.incarnation
                    ):
                        self.incarnation = entry["incarnation"] + 1
                        logger.warning(
                            f"{source or 'a peer'} says we are"
                            f" {entry['status'].upper()};"
                            f" refuting with incarnation {self.incarnation}"
                        )

                    continue

                current = self.members.get(node_id)

                if current is None:
                    if node_id == source:
                        logger.info(
                            f"{node_id} joined (incarnation {entry['incarnation']})"
                        )
                    else:
                        logger.info(
                            f"Learned of {node_id} via {source or 'a peer'}"
                            f" (incarnation {entry['incarnation']}, {entry['status']})"
                        )

                elif entry["incarnation"] > current["incarnation"]:
                    logger.info(
                        f"{node_id} has new incarnation"
                        f" {current['incarnation']} -> {entry['incarnation']}"
                        f" ({current['status']} -> {entry['status']},"
                        f" via {source or 'a peer'})"
                    )

                if current is None or entry["incarnation"] > current["incarnation"]:
                    member = {
                        "incarnation": entry["incarnation"],
                        "version": entry["version"],
                        "status": entry["status"],
                        "worker": entry["worker"],
                        "router_url": entry.get("router_url"),
                        "suspect_since": None,
                    }

                    if member["router_url"]:
                        self.peer_ids[member["router_url"]] = node_id

                    if entry["status"] == SUSPECT:
                        member["suspect_since"] = time.time()

                    self.members[node_id] = member
                    continue

                if entry["incarnation"] < current["incarnation"]:
                    continue

                if entry["version"] > current["version"]:
                    current["version"] = entry["version"]
                    current["worker"] = entry["worker"]

                if RANK[entry["status"]] > RANK[current["status"]]:
                    self._set_status(node_id, current, entry["status"], via=source)

    def record_peer(self, url, node_id):

        with self.lock:
            self.peer_ids[url] = node_id

    def _is_dead(self, url):

        member = self.members.get(self.peer_ids.get(url))
        return member is not None and member["status"] == DEAD

    def is_dead(self, url):

        with self.lock:
            return self._is_dead(url)

    def peer_urls(self, seeds):

        # Seeds plus every member we have heard of, minus ourselves and the dead
        with self.lock:
            urls = set(seeds)
            urls.update(m["router_url"] for m in self.members.values() if m["router_url"])
            urls.discard(self.router_url)
            return sorted(url for url in urls if not self._is_dead(url))

    def name_for(self, url):

        with self.lock:
            return self.peer_ids.get(url, url)

    def start_round(self):

        with self.lock:
            self.version += 1
            return self.version

    def suspect(self, url):

        with self.lock:
            node_id = self.peer_ids.get(url)
            member = self.members.get(node_id)
            if member is not None and member["status"] == ALIVE:
                self._set_status(node_id, member, SUSPECT)

    def expire_suspects(self, timeout, now=None):

        now = time.time() if now is None else now

        with self.lock:
            for node_id, member in self.members.items():
                if (
                    member["status"] == SUSPECT
                    and now - member["suspect_since"] > timeout
                ):
                    self._set_status(node_id, member, DEAD)

    def view(self):

        with self.lock:
            view = {ALIVE: [self.node_id], SUSPECT: [], DEAD: []}
            for node_id, member in self.members.items():
                view[member["status"]].append(node_id)

        return {status: sorted(ids) for status, ids in view.items()}

    def alive_workers(self):

        with self.lock:
            return [
                dict(member["worker"])
                for member in self.members.values()
                if member["status"] == ALIVE
            ]
