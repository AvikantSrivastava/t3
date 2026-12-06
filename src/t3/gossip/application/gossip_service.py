"""SWIM-style gossip loop.

Each round, send our membership table to `fanout` random peers. A peer that
doesn't answer is probed indirectly through other peers, then marked suspect,
then dead after a timeout. The alive workers are handed to the node state for
routing.
"""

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

        self.membership = membership or Membership(self.node_id)

        self.client = client or SwimClient(self.config.ping_timeout)

    def table(self):

        return self.membership.table(self.state.local_worker())

    def merge(self, table, source=None):

        self.membership.merge(table, source)

    # Direct ping; the reply carries the peer's table

    def send_ping(self, url):

        try:
            peer_id, members = self.client.ping(url, self.table(), self.node_id)

            self.membership.record_peer(url, peer_id)

            self.membership.merge(members, source=peer_id)

            logger.debug(f"Ping {peer_id} ok, merged {len(members)} entries")

            return True

        except SwimError, KeyError, TypeError:
            logger.debug(f"Ping {self.membership.name_for(url)} failed")
            return False

    # Direct ping, then ask other peers to ping indirectly.
    # Returns "direct", "indirect" or None.

    def probe(self, url):

        if self.send_ping(url):
            return "direct"

        others = [p for p in self.config.peer_router_urls if p != url]

        helpers = random.sample(others, min(self.config.gossip_fanout, len(others)))

        target = self.membership.name_for(url)
        asked = ", ".join(self.membership.name_for(h) for h in helpers) or "nobody"

        logger.info(f"Direct ping to {target} failed; asking {asked} to ping it")

        for helper in helpers:
            if self.client.ping_req(helper, url):
                return "indirect"

        return None

    def tick(self):

        round_no = self.membership.start_round()

        peers = [
            p for p in self.config.peer_router_urls if not self.membership.is_dead(p)
        ]

        probed = []

        for url in random.sample(peers, min(self.config.gossip_fanout, len(peers))):
            started = time.perf_counter()
            outcome = self.probe(url)
            elapsed_ms = (time.perf_counter() - started) * 1000
            name = self.membership.name_for(url)

            if outcome is None:
                self.membership.suspect(url)
                probed.append(f"{name} FAILED")
            elif outcome == "indirect":
                probed.append(f"{name} ok via ping-req {elapsed_ms:.0f}ms")
            else:
                probed.append(f"{name} ok {elapsed_ms:.0f}ms")

        self.membership.expire_suspects(self.config.suspect_timeout)

        self.publish()

        self.log_round(round_no, probed)

    def log_round(self, round_no, probed):

        view = self.membership.view()

        line = (
            f"round {round_no} | probed {', '.join(probed) or 'nobody'}"
            f" | view alive={len(view['alive'])} suspect={len(view['suspect'])}"
            f" dead={len(view['dead'])}"
        )

        for status in ("suspect", "dead"):
            if view[status]:
                line += f" {status}=[{','.join(view[status])}]"

        logger.info(line)

    # Give the router the workers we believe are alive

    def publish(self):

        workers = [self.state.local_worker()]
        workers.extend(self.membership.alive_workers())

        try:
            self.state.replace_gossip_workers(workers)
        except ValueError as exc:
            logger.warning(f"Gossip snapshot rejected: {exc}")

    def run(self):

        # Give peers started at the same moment time to start listening
        self.state.stop.wait(self.config.gossip_interval)

        while not self.state.stop.is_set():
            try:
                self.tick()
            except Exception:
                logger.exception("Gossip round failed")

            self.state.stop.wait(self.config.gossip_interval)
