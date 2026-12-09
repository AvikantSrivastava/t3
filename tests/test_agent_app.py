from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from t3.agent.app import create_app
from t3.agent.config import AgentConfig


BASE = AgentConfig(
    node_id="n1",
    model_type="small",
    url="http://127.0.0.1:1",
    allowed_engine_urls=frozenset({"http://127.0.0.1:1"}),
    metrics_interval=1,
    metrics_max_age=5,
    peer_router_urls=("http://127.0.0.1:2",),
    gossip_interval=0.1,
    gossip_fanout=3,
    ping_timeout=0.1,
    suspect_timeout=1,
    routing_enabled=False,
    checkpointing_enabled=False,
)


@pytest.fixture
def client():
    with TestClient(create_app(BASE)) as c:
        yield c


def test_health(client):
    assert client.get("/health").json() == {"status": "alive"}


def test_members_lists_self(client):
    body = client.get("/swim/members").json()
    assert body["node_id"] == "n1"
    assert body["members"]["n1"]["status"] == "alive"


def test_ping_merges_sender(client):
    table = {
        "n2": {
            "incarnation": 1,
            "version": 1,
            "status": "alive",
            "worker": {"id": "n2"},
        }
    }
    reply = client.post("/swim/ping", json={"members": table})
    assert reply.json()["from"] == "n1"
    assert "n2" in reply.json()["members"]


def test_routing_disabled_means_no_route(client):
    assert client.post("/route", json={"text": "hi"}).status_code == 404


def test_checkpointing_endpoints_mount_when_enabled():
    app = create_app(replace(BASE, checkpointing_enabled=True))
    with TestClient(app) as c:
        # Mounted (not 404); the fake engine URL is unreachable, hence 502
        assert c.get("/checkpoints/slots").status_code == 502
