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
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.path
            or parsed.query or parsed.fragment or parsed.port == 0
            or any(char.isspace() for char in url)):
        raise ValueError("Proxy URL must be an HTTP(S) origin")
    return url


def secret(name):
    value = required_env(name)
    if len(value) < 32 or value.startswith("replace-with-"):
        raise ValueError(name + " must be a real secret of at least 32 characters")
    return value


@dataclass(frozen=True)
class GatewayConfig:
    proxy_urls: tuple[str, ...]
    router_api_token: str
    gateway_api_token: str


def load_config():
    proxy_urls = []
    for url in required_env("GATEWAY_PROXY_URLS").split(","):
        proxy_url = proxy_address(url)
        if proxy_url in proxy_urls:
            raise ValueError("Duplicate proxy URL")
        proxy_urls.append(proxy_url)
    router_api_token = secret("ROUTER_API_TOKEN")
    gateway_api_token = secret("GATEWAY_API_TOKEN")
    if router_api_token == gateway_api_token:
        raise ValueError("Gateway and internal router tokens must differ")
    return GatewayConfig(tuple(proxy_urls), router_api_token, gateway_api_token)
