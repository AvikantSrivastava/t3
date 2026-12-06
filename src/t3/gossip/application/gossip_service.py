"""SWIM-style gossip loop.

Each round, send our membership table to `fanout` random peers. A peer that
doesn't answer is probed indirectly through other peers, then marked suspect,
then dead after a timeout. The alive workers are handed to the node state for
routing.
"""

import logging
import random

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

    def merge(self, table):

        self.membership.merge(table)

    # Direct ping; the reply carries the peer's table

    def send_ping(self, url):

        try:

            peer_id, members = self.client.ping(url, self.table())

            self.membership.record_peer(url, peer_id)

            self.membership.merge(members)

            return True

        except (SwimError, KeyError, TypeError):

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

        return any(self.client.ping_req(helper, url) for helper in helpers)

    def tick(self):

        self.membership.start_round()

        peers = [
            p for p in self.config.peer_router_urls
            if not self.membership.is_dead(p)
        ]

        for url in random.sample(
            peers,
            min(self.config.gossip_fanout, len(peers))
        ):

            if not self.probe(url):
                self.membership.suspect(url)

        self.membership.expire_suspects(self.config.suspect_timeout)

        self.publish()

    # Give the router the workers we believe are alive

    def publish(self):

        workers = [self.state.local_worker()]
        workers.extend(self.membership.alive_workers())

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
