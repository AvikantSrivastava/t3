import logging
import time
from threading import Lock

logger = logging.getLogger(__name__)

ALIVE = "alive"
SUSPECT = "suspect"
DEAD = "dead"

SEVERITY = {ALIVE: 0, SUSPECT: 1, DEAD: 2}


class Membership:
    def __init__(self, node_id, incarnation=None, router_url=None):

        self.node_id = node_id
        self.router_url = router_url
        self.incarnation = int(time.time()) if incarnation is None else incarnation
        self.version = 0
        self.members = {}
        self.node_id_by_url = {}
        self.lock = Lock()

    def table(self, own_worker):

        with self.lock:
            table = {
                node_id: {
                    "incarnation": member["incarnation"],
                    "version": member["version"],
                    "status": member["status"],
                    "worker": member["worker"],
                    "router_url": member["router_url"],
                }
                for node_id, member in self.members.items()
            }

            table[self.node_id] = {
                "incarnation": self.incarnation,
                "version": self.version,
                "status": ALIVE,
                "worker": own_worker,
                "router_url": self.router_url,
            }

        return table

    def merge(self, table, source=None):

        via = source or "a peer"

        with self.lock:
            for node_id, entry in table.items():
                if node_id == self.node_id:
                    self._refute_if_suspected(entry, via)
                else:
                    self._merge_member(node_id, entry, source, via)

    def _refute_if_suspected(self, entry, via):

        if entry["status"] == ALIVE or entry["incarnation"] < self.incarnation:
            return

        self.incarnation = entry["incarnation"] + 1

        logger.warning(
            f"{via} says we are {entry['status'].upper()};"
            f" refuting with incarnation {self.incarnation}"
        )

    def _merge_member(self, node_id, entry, source, via):

        current = self.members.get(node_id)

        if current is None:
            self._log_new_member(node_id, entry, source, via)
            self._store_member(node_id, entry)
            return

        if entry["incarnation"] > current["incarnation"]:
            logger.info(
                f"{node_id} has new incarnation"
                f" {current['incarnation']} -> {entry['incarnation']}"
                f" ({current['status']} -> {entry['status']}, via {via})"
            )
            self._store_member(node_id, entry)
            return

        if entry["incarnation"] < current["incarnation"]:
            return

        if entry["version"] > current["version"]:
            current["version"] = entry["version"]
            current["worker"] = entry["worker"]

        if SEVERITY[entry["status"]] > SEVERITY[current["status"]]:
            self._set_status(node_id, current, entry["status"], via=source)

    def _log_new_member(self, node_id, entry, source, via):

        if node_id == source:
            logger.info(f"{node_id} joined (incarnation {entry['incarnation']})")
        else:
            logger.info(
                f"Learned of {node_id} via {via}"
                f" (incarnation {entry['incarnation']}, {entry['status']})"
            )

    def _store_member(self, node_id, entry):

        member = {
            "incarnation": entry["incarnation"],
            "version": entry["version"],
            "status": entry["status"],
            "worker": entry["worker"],
            "router_url": entry.get("router_url"),
            "suspect_since": time.time() if entry["status"] == SUSPECT else None,
        }

        if member["router_url"]:
            self.node_id_by_url[member["router_url"]] = node_id

        self.members[node_id] = member

    def _set_status(self, node_id, member, status, via=None):

        if member["status"] != status:
            suffix = f" (via {via})" if via else ""
            logger.info(f"{node_id} is now {status.upper()}{suffix}")

        member["status"] = status

        if status == SUSPECT:
            member["suspect_since"] = time.time()

    def record_peer(self, url, node_id):

        with self.lock:
            self.node_id_by_url[url] = node_id

    def _is_dead(self, url):

        member = self.members.get(self.node_id_by_url.get(url))
        return member is not None and member["status"] == DEAD

    def peer_urls(self, seed_urls):

        with self.lock:
            urls = set(seed_urls)
            urls.update(
                member["router_url"]
                for member in self.members.values()
                if member["router_url"]
            )
            urls.discard(self.router_url)
            return sorted(url for url in urls if not self._is_dead(url))

    def node_id_for(self, url):

        with self.lock:
            return self.node_id_by_url.get(url, url)

    def start_round(self):

        with self.lock:
            self.version += 1
            return self.version

    def suspect(self, url):

        with self.lock:
            node_id = self.node_id_by_url.get(url)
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

        return {status: sorted(node_ids) for status, node_ids in view.items()}

    def alive_workers(self):

        with self.lock:
            return [
                dict(member["worker"])
                for member in self.members.values()
                if member["status"] == ALIVE
            ]
