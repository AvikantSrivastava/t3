import logging
import random
import time

from t3.gossip.domain.membership import Membership
from t3.gossip.infrastructure.swim_client import SwimClient, SwimError

logger = logging.getLogger(__name__)


class Gossip:
    def __init__(self, state, membership=None, client=None):

        self.state = state
        self.config = state.config
        self.node_id = state.config.node_id
        self.membership = membership or Membership(
            self.node_id, router_url=self.config.advertise_url
        )
        self.client = client or SwimClient(self.config.ping_timeout)

    def table(self):

        return self.membership.table(self.state.local_worker())

    def merge(self, table, source=None):

        self.membership.merge(table, source)

    def peer_urls(self):

        return self.membership.peer_urls(self.config.peer_router_urls)

    def send_ping(self, url):

        try:
            peer_id, members = self.client.ping(url, self.table(), self.node_id)
            self.membership.record_peer(url, peer_id)
            self.membership.merge(members, source=peer_id)
            logger.debug(f"Ping {peer_id} ok, merged {len(members)} entries")
            return True

        except SwimError, KeyError, TypeError:
            logger.debug(f"Ping {self.membership.node_id_for(url)} failed")
            return False

    def probe(self, url):

        if self.send_ping(url):
            return "direct"

        other_peers = [peer for peer in self.peer_urls() if peer != url]
        helpers = random.sample(
            other_peers, min(self.config.gossip_fanout, len(other_peers))
        )

        target = self.membership.node_id_for(url)
        helper_names = ", ".join(self.membership.node_id_for(h) for h in helpers)

        logger.info(
            f"Direct ping to {target} failed; asking {helper_names or 'nobody'} to ping it"
        )

        for helper in helpers:
            if self.client.ping_req(helper, url):
                return "indirect"

        return None

    def tick(self):

        round_number = self.membership.start_round()
        peers = self.peer_urls()
        probe_results = []

        for url in random.sample(peers, min(self.config.gossip_fanout, len(peers))):
            started = time.perf_counter()
            outcome = self.probe(url)
            elapsed_ms = (time.perf_counter() - started) * 1000
            name = self.membership.node_id_for(url)

            if outcome is None:
                self.membership.suspect(url)
                probe_results.append(f"{name} FAILED")
            elif outcome == "indirect":
                probe_results.append(f"{name} ok via ping-req {elapsed_ms:.0f}ms")
            else:
                probe_results.append(f"{name} ok {elapsed_ms:.0f}ms")

        self.membership.expire_suspects(self.config.suspect_timeout)
        self.publish()
        self.log_round(round_number, probe_results)

    def log_round(self, round_number, probe_results):

        view = self.membership.view()

        line = (
            f"round {round_number} | probed {', '.join(probe_results) or 'nobody'}"
            f" | view alive={len(view['alive'])} suspect={len(view['suspect'])}"
            f" dead={len(view['dead'])}"
        )

        for status in ("suspect", "dead"):
            if view[status]:
                line += f" {status}=[{','.join(view[status])}]"

        logger.info(line)

    def publish(self):

        workers = [self.state.local_worker(), *self.membership.alive_workers()]

        try:
            self.state.replace_gossip_workers(workers)
        except ValueError as exc:
            logger.warning(f"Gossip snapshot rejected: {exc}")

    def run(self):

        self.state.stop.wait(self.config.gossip_interval)

        while not self.state.stop.is_set():
            try:
                self.tick()
            except Exception:
                logger.exception("Gossip round failed")

            self.state.stop.wait(self.config.gossip_interval)
