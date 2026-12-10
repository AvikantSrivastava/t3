import socket
import time
from dataclasses import replace
from threading import Thread
from types import SimpleNamespace

import pytest
import requests
import uvicorn
from fastapi.testclient import TestClient

from t3.agent.app import create_app
from t3.agent.config import AgentConfig
from t3.devtools.fake_engine import make_server


def config(peers, **overrides):
    return replace(
        AgentConfig(
            node_id="proxy",
            model_type="small",
            engine_url="http://127.0.0.1:1",
            metrics_interval=1,
            metrics_max_age=5,
            peer_router_urls=("http://127.0.0.1:2", *peers),
            gossip_interval=3600,
            gossip_fanout=1,
            ping_timeout=0.1,
            suspect_timeout=1,
            routing_enabled=True,
            checkpointing_enabled=False,
            advertise_url="http://127.0.0.1:1",
        ),
        **overrides,
    )


@pytest.fixture
def agents():
    urls, servers = {}, []
    for name in ("w-small small", "w-large large"):
        node_id = name.split()[0]
        engine = make_server("127.0.0.1", 0, name)
        Thread(target=engine.serve_forever, daemon=True).start()

        app = create_app(
            config(
                (),
                node_id=node_id,
                engine_url=f"http://127.0.0.1:{engine.server_address[1]}",
                routing_enabled=False,
            )
        )
        listener = socket.create_server(("127.0.0.1", 0))
        agent = uvicorn.Server(uvicorn.Config(app, log_config=None))
        thread = Thread(target=agent.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()

        urls[node_id] = f"http://127.0.0.1:{listener.getsockname()[1]}"
        servers.append((engine, agent, thread))

    while not all(agent.started for _, agent, _ in servers):
        time.sleep(0.01)

    yield urls

    for engine, agent, thread in servers:
        agent.should_exit = True
        thread.join(timeout=10)
        engine.shutdown()
        engine.server_close()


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
def make_client(agents):
    clients = []

    def make(workers=None, **overrides):
        app = create_app(config(agents.values(), **overrides), classify=classify)
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        if workers is None:
            workers = [
                worker("proxy", "small", "http://127.0.0.1:1"),
                worker("w-small", "small", agents["w-small"]),
                worker("w-large", "large", agents["w-large"]),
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
    answer = f"[{expected_worker} {model_type}] echo: {text}"
    assert response.json() == {
        "answer": answer,
        "complexity": label,
        "worker": expected_worker,
        "model_type": model_type,
        "failed_workers": [],
        "prompt_tokens": 0,
        "cached_tokens": 0,
        "answer_tokens": len(answer.split(" ")),
        "resumed": False,
        "proxy": "proxy",
    }


def test_route_accepts_a_conversation_and_limits_the_answer(make_client):
    messages = [
        {"role": "user", "content": "hard first question"},
        {"role": "assistant", "content": "an answer"},
        {"role": "user", "content": "easy follow up"},
    ]

    body = make_client().post("/route", json={"messages": messages, "max_tokens": 4})

    assert body.json()["worker"] == "w-small"
    assert body.json()["answer"] == "[w-small small] echo: hard"


@pytest.mark.parametrize("payload", [{}, {"text": "hi", "messages": []}])
def test_route_needs_exactly_one_input(make_client, payload):
    assert make_client().post("/route", json=payload).status_code == 422


def test_gossiped_url_outside_the_peer_list_is_ignored(make_client):
    client = make_client([worker("evil", "small", "http://evil:9000")])

    assert client.post("/route", json={"text": "easy hi"}).status_code == 503


def test_route_picks_least_busy_worker(make_client, agents):
    client = make_client(
        [
            worker("busy", "small", agents["w-small"], processing=3, deferred=2),
            worker("idle", "small", agents["w-large"], processing=0, deferred=1),
        ]
    )

    assert client.post("/route", json={"text": "easy hi"}).json()["worker"] == "idle"


def test_route_never_uses_own_engine(make_client):
    client = make_client([worker("proxy", "large", "http://127.0.0.1:1")])

    response = client.post("/route", json={"text": "hard question"})

    assert response.status_code == 503
    assert response.json()["detail"] == "No eligible workers available"


def test_route_skips_unhealthy_and_stale_workers(make_client, agents):
    stale = worker("stale", "large", agents["w-large"])
    stale["observed_at"] = time.time() - 60
    client = make_client(
        [
            worker("sick", "large", agents["w-large"], healthy=False),
            stale,
            worker("w-small", "small", agents["w-small"]),
        ]
    )

    assert client.post("/route", json={"text": "hard question"}).status_code == 503


def test_route_reports_engine_failure(make_client):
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
        "failed_workers": [],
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


@pytest.mark.parametrize("path", ["/query", "/route"])
def test_gateway_forwards_conversations_to_a_proxy(make_client, monkeypatch, path):
    from t3.gateway import proxy_client
    from t3.gateway.main import app

    proxy = make_client()
    monkeypatch.setenv("GATEWAY_PROXY_URLS", "http://node-1:9000")
    monkeypatch.setattr("t3.gateway.gateway_router.is_proxy_ready", lambda url: True)
    monkeypatch.setattr(
        proxy_client,
        "requests",
        SimpleNamespace(
            post=lambda url, json, **kwargs: proxy.post("/route", json=json),
            RequestException=requests.RequestException,
        ),
    )
    messages = [{"role": "user", "content": "easy hello"}]

    with TestClient(app) as gateway:
        answered = gateway.post(path, json={"messages": messages, "max_tokens": 3})
        rejected = gateway.post(path, json={"max_tokens": 3})

    assert answered.json()["answer"] == "[w-small small] echo:"
    assert answered.json()["answer_tokens"] == 3
    assert rejected.status_code == 422
