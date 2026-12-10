import logging
from threading import Lock

from .proxy_client import ProxyUnavailable, is_proxy_ready, send_request

logger = logging.getLogger(__name__)


class GatewayRouter:
    def __init__(self, proxy_urls):

        if not proxy_urls:
            raise ValueError("At least one proxy URL is required")

        self.proxy_urls = tuple(proxy_urls)
        self.next_index = 0
        self.lock = Lock()

    def select_proxy(self):

        with self.lock:
            start_index = self.next_index
            self.next_index = (self.next_index + 1) % len(self.proxy_urls)

        for offset in range(len(self.proxy_urls)):
            proxy_url = self.proxy_urls[(start_index + offset) % len(self.proxy_urls)]

            if is_proxy_ready(proxy_url):
                return proxy_url

        raise ProxyUnavailable("No ready proxy available")

    def route_request(self, query):

        proxy_url = self.select_proxy()
        logger.info(f"Selected proxy: {proxy_url}")
        return send_request(query, proxy_url)
