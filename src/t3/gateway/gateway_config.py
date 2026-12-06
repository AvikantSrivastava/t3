"""Read gateway deployment configuration once at startup."""

import os
from dataclasses import dataclass
from urllib.parse import urlsplit


def required_env(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError("Missing environment variable: " + name)
    return value


def proxy_address(url):
    url = url.strip().rstrip("/")
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.port == 0
        or any(char.isspace() for char in url)
    ):
        raise ValueError("Proxy URL must be an HTTP(S) origin")
    return url


@dataclass(frozen=True)
class GatewayConfig:
    proxy_urls: tuple[str, ...]


def load_config():
    proxy_urls = []
    for url in required_env("GATEWAY_PROXY_URLS").split(","):
        proxy_url = proxy_address(url)
        if proxy_url in proxy_urls:
            raise ValueError("Duplicate proxy URL")
        proxy_urls.append(proxy_url)
    return GatewayConfig(tuple(proxy_urls))
