import math
import os
from dataclasses import dataclass
from urllib.parse import urlsplit

#This file is responsible for obtaining node_id, 
# model_type and url from the deployment environment.
def required_env(name):

    value = os.getenv(name, "").strip()

    if not value:
        raise ValueError("Missing environment variable: " + name)

    return value


def engine_address(url):

    url = url.rstrip("/")
    parsed = urlsplit(url)

    if (parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.path
            or parsed.query
            or parsed.fragment):

        raise ValueError("Engine URL must be an HTTP(S) origin")

    if parsed.port == 0:
        raise ValueError("Invalid engine port")

    return url


def positive_seconds(name, default):

    value = float(os.getenv(name, str(default)))

    if not math.isfinite(value) or value <= 0:
        raise ValueError(name + " must be a finite positive number")

    return value


@dataclass(frozen=True)
class NodeConfig:

    node_id: str
    model_type: str
    url: str
    allowed_engine_urls: frozenset
    api_token: str
    metrics_interval: float
    metrics_max_age: float
    peer_router_urls: tuple
    gossip_interval: float
    gossip_fanout: int
    ping_timeout: float
    suspect_timeout: float


def load_config():

    node_id = required_env("NODE_ID")

    model_type = required_env("MODEL_TYPE").lower()

    if model_type not in {"small", "large"}:
        raise ValueError("MODEL_TYPE must be small or large")

    url = engine_address(required_env("ENGINE_URL"))

    allowed_engine_urls = {url}

    for peer_url in required_env("ALLOWED_ENGINE_URLS").split(","):
        allowed_engine_urls.add(engine_address(peer_url.strip()))

    api_token = required_env("ROUTER_API_TOKEN")

    if len(api_token) < 32 or api_token.startswith("replace-with-"):
        raise ValueError(
            "ROUTER_API_TOKEN must be a real secret of at least 32 characters"
        )

    metrics_interval = positive_seconds(
        "METRICS_INTERVAL_SECONDS", 2
    )

    metrics_max_age = positive_seconds(
        "METRICS_MAX_AGE_SECONDS", 10
    )

    if metrics_max_age <= metrics_interval:
        raise ValueError(
            "Metrics max age must exceed polling interval"
        )

    peer_router_urls = tuple(
        engine_address(peer.strip())
        for peer in required_env("PEER_ROUTER_URLS").split(",")
    )

    gossip_fanout = int(os.getenv("GOSSIP_FANOUT", "3"))

    if gossip_fanout < 1:
        raise ValueError("GOSSIP_FANOUT must be at least 1")

    return NodeConfig(
        node_id,
        model_type,
        url,
        frozenset(allowed_engine_urls),
        api_token,
        metrics_interval,
        metrics_max_age,
        peer_router_urls,
        positive_seconds("GOSSIP_INTERVAL_SECONDS", 1),
        gossip_fanout,
        positive_seconds("PING_TIMEOUT_SECONDS", 0.5),
        positive_seconds("SUSPECT_TIMEOUT_SECONDS", 3)
    )