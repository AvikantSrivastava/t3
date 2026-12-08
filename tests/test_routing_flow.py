"""Agent /route end to end: stub classifier, real fake engines over HTTP."""

import time
from dataclasses import replace
from threading import Thread

import pytest
from fastapi.testclient import TestClient

from t3.agent.app import create_app
from t3.agent.config import AgentConfig
from t3.devtools.fake_engine import make_server


@pytest.fixture
def engines():
    servers = {
        name: make_server("127.0.0.1", 0, name)
        for name in ("w-small small", "w-large large")
    }
    for server in servers.values():
        Thread(target=server.serve_forever, daemon=True).start()
    urls = {
        name.split()[0]: f"http://127.0.0.1:{server.server_address[1]}"
        for name, server in servers.items()
    }
    yield urls
    for server in servers.values():
        server.shutdown()
        server.server_close()


def config(engines):
    return AgentConfig(
        node_id="proxy",
        model_type="small",
        url="http://127.0.0.1:1",
        allowed_engine_urls=frozenset({"http://127.0.0.1:1", *engines.values()}),
        metrics_interval=1,
        metrics_max_age=5,
        peer_router_urls=("http://127.0.0.1:2",),
        # Long interval: gossip must not overwrite the workers set by the test
        gossip_interval=3600,
        gossip_fanout=1,
        ping_timeout=0.1,
        suspect_timeout=1,
        routing_enabled=True,
        checkpointing_enabled=False,
    )


def worker(id, model_type, url, processing=0, deferred=0, healthy=True):
    return {
        "id": id,
        "model_type": model_type,
        "url": url,
        "healthy": healthy,
        "processing": processing,
        "deferred": deferred,
        "observed_at": time.time(),
    }


LABELS = {"easy": "SIMPLE", "medium": "MEDIUM", "hard": "COMPLEX", "think": "REASONING"}


def classify(text):
    return LABELS[text.split()[0]]


@pytest.fixture
def make_client(engines):
    clients = []

    def make(workers=None, **overrides):
        app = create_app(replace(config(engines), **overrides), classify=classify)
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        if workers is None:
            workers = [
                worker("proxy", "small", "http://127.0.0.1:1"),
                worker("w-small", "small", engines["w-small"]),
                worker("w-large", "large", engines["w-large"]),
            ]
        app.state.agent.replace_gossip_workers(workers)
        return client

    yield make

    for client in clients:
        client.__exit__(None, None, None)


@pytest.mark.parametrize(
    "text, label, expected_worker, model_type",
    [
        ("easy hi", "SIMPLE", "w-small", "small"),
        ("medium what is kafka", "MEDIUM", "w-small", "small"),
        ("hard compare raft and paxos", "COMPLEX", "w-large", "large"),
        ("think prove primes are infinite", "REASONING", "w-large", "large"),
    ],
)
def test_route_sends_query_to_matching_engine(
    make_client, text, label, expected_worker, model_type
):
    response = make_client().post("/route", json={"text": text})

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "answer": f"[{expected_worker} {model_type}] echo: {text}",
        "complexity": label,
        "worker": expected_worker,
        "model_type": model_type,
        "proxy": "proxy",
    }


def test_route_picks_least_busy_worker(make_client, engines):
    client = make_client(
        [
            worker("busy", "small", engines["w-small"], processing=3, deferred=2),
            worker("idle", "small", engines["w-large"], processing=0, deferred=1),
        ]
    )

    assert client.post("/route", json={"text": "easy hi"}).json()["worker"] == "idle"


def test_route_never_uses_own_engine(make_client):
    client = make_client([worker("proxy", "large", "http://127.0.0.1:1")])

    response = client.post("/route", json={"text": "hard question"})

    assert response.status_code == 503
    assert response.json()["detail"] == "No eligible workers available"


def test_route_skips_unhealthy_and_stale_workers(make_client, engines):
    stale = worker("stale", "large", engines["w-large"])
    stale["observed_at"] = time.time() - 60
    client = make_client(
        [
            worker("sick", "large", engines["w-large"], healthy=False),
            stale,
            worker("w-small", "small", engines["w-small"]),
        ]
    )

    assert client.post("/route", json={"text": "hard question"}).status_code == 503


def test_route_reports_engine_failure(make_client):
    # Allowed but nothing listens there
    client = make_client([worker("gone", "small", "http://127.0.0.1:1")])

    response = client.post("/route", json={"text": "easy hi"})

    assert response.status_code == 502


def test_ready_lists_peers_but_not_self(make_client):
    body = make_client().get("/ready").json()

    assert body == {"status": "ready", "available_peers": ["w-small", "w-large"]}


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self.body = body

    def json(self):
        return self.body


def test_gateway_returns_routing_decision(monkeypatch):
    from t3.gateway import proxy_client
    from t3.gateway.main import app

    monkeypatch.setenv("GATEWAY_PROXY_URLS", "http://node-1:9000")
    monkeypatch.setattr(
        proxy_client.requests, "get", lambda *a, **k: FakeResponse(200, {})
    )
    decision = {
        "answer": "hello",
        "complexity": "SIMPLE",
        "worker": "node-2",
        "model_type": "small",
        "proxy": "node-1",
    }
    monkeypatch.setattr(
        proxy_client.requests,
        "post",
        lambda *a, **k: FakeResponse(200, {**decision, "extra": "dropped"}),
    )

    with TestClient(app) as client:
        response = client.post("/query", json={"text": "hi"})

    assert response.status_code == 200
    assert response.json() == decision
