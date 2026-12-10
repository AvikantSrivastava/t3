import logging
from itertools import pairwise
from threading import Lock
from uuid import uuid4

from .proxy_client import ProxyLost, ProxyUnavailable, is_proxy_ready, send_request
from .telemetry import PROXY_SWITCHES, node_name

logger = logging.getLogger(__name__)


class GatewayRouter:
    def __init__(self, proxy_urls):

        if not proxy_urls:
            raise ValueError("At least one proxy URL is required")

        self.proxy_urls = tuple(proxy_urls)
        self.next_index = 0
        self.lock = Lock()

    def select_proxy(self, skip=()):

        with self.lock:
            start_index = self.next_index
            self.next_index = (self.next_index + 1) % len(self.proxy_urls)

        for offset in range(len(self.proxy_urls)):
            proxy_url = self.proxy_urls[(start_index + offset) % len(self.proxy_urls)]

            if proxy_url not in skip and is_proxy_ready(proxy_url):
                return proxy_url

        raise ProxyUnavailable("No ready proxy available")

    def route_request(self, query):

        # Ours, never the client's: it lets a proxy attach to a running answer
        query = {**query, "request_id": uuid4().hex, "resume": False}
        failed_urls = []
        lost_urls = []
        last_failure = None

        while True:
            try:
                proxy_url = self.select_proxy(skip=failed_urls)
            except ProxyUnavailable as exc:
                raise last_failure or exc

            logger.info(f"Selected proxy: {proxy_url}")

            try:
                answer = send_request(query, proxy_url)

                for from_url, to_url in pairwise([*lost_urls, proxy_url]):
                    PROXY_SWITCHES.labels(node_name(from_url), node_name(to_url)).inc()

                return answer

            except (ProxyLost, ProxyUnavailable) as exc:
                logger.warning(f"Trying another proxy than {proxy_url}: {exc}")
                failed_urls.append(proxy_url)
                last_failure = exc

                if isinstance(exc, ProxyLost):
                    lost_urls.append(proxy_url)
                    # A worker may still be generating for it
                    query["resume"] = True
