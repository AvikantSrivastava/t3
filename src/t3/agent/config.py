import math
import os
from dataclasses import dataclass
from urllib.parse import urlsplit

from t3.routing.domain.complexity import MODEL_TYPES
from t3.routing.infrastructure.complexity_classifier import MODEL_NAME


def required_env(name):

    value = os.getenv(name, "").strip()

    if not value:
        raise ValueError(f"Missing environment variable: {name}")

    return value


def engine_address(url):

    url = url.rstrip("/")
    parsed = urlsplit(url)

    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Engine URL must be an HTTP(S) origin")

    if parsed.port == 0:
        raise ValueError("Invalid engine port")

    return url


def positive_seconds(name, default):

    value = float(os.getenv(name, str(default)))

    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite positive number")

    return value


def flag(name, default):

    value = os.getenv(name, "true" if default else "false").strip().lower()

    if value in {"1", "true", "yes", "on"}:
        return True

    if value in {"0", "false", "no", "off"}:
        return False

    raise ValueError(f"{name} must be true or false")


@dataclass(frozen=True)
class AgentConfig:
    node_id: str
    model_type: str
    url: str
    allowed_engine_urls: frozenset
    metrics_interval: float
    metrics_max_age: float

    peer_router_urls: tuple
    gossip_interval: float
    gossip_fanout: int
    ping_timeout: float
    suspect_timeout: float

    routing_enabled: bool
    checkpointing_enabled: bool

    classifier_model: str = MODEL_NAME

    # This agent's own router URL, gossiped so peers can find it
    advertise_url: str | None = None
    # The engine's --slot-save-path, shared with the agent inside the pod
    slot_save_path: str = "/var/lib/t3/slots"
    # Where checkpoint blobs are shipped; unset keeps them in memory
    blob_store_url: str | None = None


def load_config():

    node_id = required_env("NODE_ID")

    model_type = required_env("MODEL_TYPE").lower()

    if model_type not in MODEL_TYPES:
        raise ValueError("MODEL_TYPE must be small or large")

    url = engine_address(required_env("ENGINE_URL"))

    allowed_engine_urls = {url}

    for peer_url in required_env("ALLOWED_ENGINE_URLS").split(","):
        allowed_engine_urls.add(engine_address(peer_url.strip()))

    metrics_interval = positive_seconds("METRICS_INTERVAL_SECONDS", 2)

    metrics_max_age = positive_seconds("METRICS_MAX_AGE_SECONDS", 10)

    if metrics_max_age <= metrics_interval:
        raise ValueError("Metrics max age must exceed polling interval")

    # Skip ourselves so all agents can share one peer list
    advertise_url = os.getenv("ADVERTISE_URL", "").strip()
    advertise_url = engine_address(advertise_url) if advertise_url else None

    peer_router_urls = tuple(
        peer
        for peer in (
            engine_address(raw.strip())
            for raw in required_env("PEER_ROUTER_URLS").split(",")
        )
        if peer != advertise_url
    )

    gossip_fanout = int(os.getenv("GOSSIP_FANOUT", "3"))

    if gossip_fanout < 1:
        raise ValueError("GOSSIP_FANOUT must be at least 1")

    blob_store_url = os.getenv("BLOB_STORE_URL", "").strip()
    blob_store_url = engine_address(blob_store_url) if blob_store_url else None

    return AgentConfig(
        node_id=node_id,
        model_type=model_type,
        url=url,
        allowed_engine_urls=frozenset(allowed_engine_urls),
        metrics_interval=metrics_interval,
        metrics_max_age=metrics_max_age,
        peer_router_urls=peer_router_urls,
        gossip_interval=positive_seconds("GOSSIP_INTERVAL_SECONDS", 1),
        gossip_fanout=gossip_fanout,
        ping_timeout=positive_seconds("PING_TIMEOUT_SECONDS", 0.5),
        suspect_timeout=positive_seconds("SUSPECT_TIMEOUT_SECONDS", 3),
        routing_enabled=flag("ROUTING_ENABLED", True),
        checkpointing_enabled=flag("CHECKPOINTING_ENABLED", False),
        classifier_model=os.getenv("CLASSIFIER_MODEL", "").strip() or MODEL_NAME,
        advertise_url=advertise_url,
        slot_save_path=os.getenv("SLOT_SAVE_PATH", "").strip() or "/var/lib/t3/slots",
        blob_store_url=blob_store_url,
    )
