"""Select a ready peer in round-robin order and forward the query."""
import logging
from threading import Lock

from .proxy_client import check_proxy_ready, send_request, ProxyUnavailable

logger = logging.getLogger(__name__)


class GatewayRouter:
    def __init__(self, proxy_urls, router_api_token):
        if not proxy_urls:
            raise ValueError("At least one proxy URL is required")
        self.proxy_urls = tuple(proxy_urls)
        self.router_api_token = router_api_token
        self.index = 0
        self.lock = Lock()

    def select_proxy(self):
        # Reserve a starting index safely; do not hold the lock during HTTP.
        with self.lock:
            start_index = self.index
            self.index = (self.index + 1) % len(self.proxy_urls)

        for i in range(len(self.proxy_urls)):
            index = (start_index + i) % len(self.proxy_urls)
            selected_proxy = self.proxy_urls[index]
            if check_proxy_ready(selected_proxy, self.router_api_token):
                return selected_proxy

        raise ProxyUnavailable("No ready proxy available")

    def route_request(self, text):
        selected_proxy = self.select_proxy()
        logger.info("Selected proxy: %s", selected_proxy)
        # No automatic retry after dispatch: inference may already be running.
        answer = send_request(text, selected_proxy, self.router_api_token)
        return answer
