import math
import os
from dataclasses import dataclass
from urllib.parse import urlsplit

from t3.routing.domain.complexity import MODEL_TYPES
from t3.routing.infrastructure.complexity_classifier import MODEL_NAME

DEFAULT_SLOT_SAVE_PATH = "/var/lib/t3/slots"
DEFAULT_BLOB_STORE_BUCKET = "kv-cache"


def required_env(name):

    value = os.getenv(name, "").strip()

    if not value:
        raise ValueError(f"Missing environment variable: {name}")

    return value


def optional_env(name, default=None):

    return os.getenv(name, "").strip() or default


def http_origin(url):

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
        raise ValueError(f"{url!r} must be an HTTP(S) origin")

    if parsed.port == 0:
        raise ValueError(f"{url!r} has an invalid port")

    return url


def origin_list(name):

    return [http_origin(url.strip()) for url in required_env(name).split(",")]


def optional_origin(name):

    url = optional_env(name)
    return http_origin(url) if url else None


def positive_seconds(name, default):

    value = float(os.getenv(name, str(default)))

    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite positive number")

    return value


def env_flag(name, default):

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
    engine_url: str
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
    advertise_url: str | None = None
    slot_save_path: str = DEFAULT_SLOT_SAVE_PATH
    blob_store_url: str | None = None
    blob_store_bucket: str = DEFAULT_BLOB_STORE_BUCKET
    checkpoint_interval: float = 30


def load_config():

    model_type = required_env("MODEL_TYPE").lower()

    if model_type not in MODEL_TYPES:
        raise ValueError("MODEL_TYPE must be small or large")

    engine_url = http_origin(required_env("ENGINE_URL"))

    metrics_interval = positive_seconds("METRICS_INTERVAL_SECONDS", 2)
    metrics_max_age = positive_seconds("METRICS_MAX_AGE_SECONDS", 10)

    if metrics_max_age <= metrics_interval:
        raise ValueError("Metrics max age must exceed polling interval")

    advertise_url = optional_origin("ADVERTISE_URL")

    gossip_fanout = int(os.getenv("GOSSIP_FANOUT", "3"))

    if gossip_fanout < 1:
        raise ValueError("GOSSIP_FANOUT must be at least 1")

    return AgentConfig(
        node_id=required_env("NODE_ID"),
        model_type=model_type,
        engine_url=engine_url,
        allowed_engine_urls=frozenset(
            {engine_url, *origin_list("ALLOWED_ENGINE_URLS")}
        ),
        metrics_interval=metrics_interval,
        metrics_max_age=metrics_max_age,
        peer_router_urls=tuple(
            url for url in origin_list("PEER_ROUTER_URLS") if url != advertise_url
        ),
        gossip_interval=positive_seconds("GOSSIP_INTERVAL_SECONDS", 1),
        gossip_fanout=gossip_fanout,
        ping_timeout=positive_seconds("PING_TIMEOUT_SECONDS", 0.5),
        suspect_timeout=positive_seconds("SUSPECT_TIMEOUT_SECONDS", 3),
        routing_enabled=env_flag("ROUTING_ENABLED", True),
        checkpointing_enabled=env_flag("CHECKPOINTING_ENABLED", False),
        classifier_model=optional_env("CLASSIFIER_MODEL", MODEL_NAME),
        advertise_url=advertise_url,
        slot_save_path=optional_env("SLOT_SAVE_PATH", DEFAULT_SLOT_SAVE_PATH),
        blob_store_url=optional_origin("BLOB_STORE_URL"),
        blob_store_bucket=optional_env("BLOB_STORE_BUCKET", DEFAULT_BLOB_STORE_BUCKET),
        checkpoint_interval=positive_seconds("CHECKPOINT_INTERVAL_SECONDS", 30),
    )
