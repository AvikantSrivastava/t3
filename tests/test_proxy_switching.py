import json
import socket
import time
from dataclasses import replace
from threading import Thread

import pytest
import requests
import uvicorn
from prometheus_client import REGISTRY
from fastapi.testclient import TestClient
from test_agent_app import BASE
from test_hot_switching import worker

from t3.agent.app import create_app
from t3.gateway import gateway_router
from t3.gateway.gateway_router import GatewayRouter
from t3.gateway.proxy_client import ProxyLost, ProxyRequestError, ProxyUnavailable
from t3.routing.application import running_answers
from t3.routing.application.running_answers import RunningAnswers
from t3.routing.infrastructure.engine_client import EngineUnavailable

ID = "r1"
WORDS = [f"{i} " for i in range(40)]


class SlowEngine:
    def __init__(self):
        self.prompts = 0
        self.closed = False

    def prompt(self, messages, thinking):
        self.prompts += 1
        return "prompt"

    def segment(self, prompt, tokens, limit):
        try:
            for i in range(len(tokens), len(WORDS)):
                time.sleep(0.02)
                yield {"tokens": [i], "text": WORDS[i]}
            yield {"finished": True, "usage": {"prompt_tokens": 1, "cached_tokens": 0}}
        finally:
            self.closed = True


@pytest.fixture
def worker_node():
    app = create_app(replace(BASE, node_id="w"))
    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_config=None))
    thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    app.state.engine = SlowEngine()
    app.url = f"http://127.0.0.1:{listener.getsockname()[1]}"
    yield app
    server.should_exit = True
    thread.join(timeout=10)


def lose_a_proxy_mid_answer(node, tokens=(), words=3):
    body = {
        "messages": [{"role": "user", "content": "hi"}],
        "request_id": ID,
        "tokens": list(tokens),
        "text": "".join(WORDS[: len(tokens)]),
    }
    with requests.post(f"{node.url}/generate", json=body, stream=True) as response:
        lines = response.iter_lines()
        return [json.loads(next(lines)) for _ in range(words)]


def take_over(node, **payload):
    app = create_app(replace(BASE, routing_enabled=True), classify=lambda _: "COMPLEX")
    with TestClient(app) as client:
        app.state.agent.fresh_workers = lambda: [{**worker("w"), "url": node.url}]
        body = {"text": "hi", "request_id": ID, "resume": True, **payload}
        response = client.post("/route", json=body)
        return response, client.get("/metrics").text


def test_new_proxy_gets_the_whole_answer_without_generating_it_again(worker_node):
    lose_a_proxy_mid_answer(worker_node)

    response, metrics = take_over(worker_node)

    assert response.json()["answer"] == "".join(WORDS).strip()
    assert response.json()["answer_tokens"] == len(WORDS)
    assert response.json()["resumed"]
    assert worker_node.state.engine.prompts == 1
    assert 't3_proxy_switches_total{answer="resumed"} 1.0' in metrics
    assert "t3_answers_survived_total 1.0" in metrics


def test_proxy_lost_after_a_worker_switch_still_gives_the_whole_answer(worker_node):
    chunks = lose_a_proxy_mid_answer(worker_node, tokens=range(10))
    assert chunks[0]["tokens"] == [10]

    assert take_over(worker_node)[0].json()["answer"] == "".join(WORDS).strip()


def test_answer_no_worker_has_starts_again(worker_node):
    response, metrics = take_over(worker_node)

    assert response.json()["answer"] == "".join(WORDS).strip()
    assert not response.json()["resumed"]
    assert 't3_proxy_switches_total{answer="restarted"} 1.0' in metrics


def test_the_worker_refuses_to_become_its_own_proxy(worker_node):
    app = create_app(replace(BASE, routing_enabled=True), classify=lambda _: "COMPLEX")
    with TestClient(app) as client:
        app.state.agent.fresh_workers = lambda: [worker("w")]
        app.state.answers.token_count = lambda request_id: 0
        body = {"text": "hi", "request_id": ID, "resume": True}
        assert client.post("/route", json=body).status_code == 503


def test_answer_nobody_reads_stops_the_engine(worker_node, monkeypatch):
    monkeypatch.setattr(running_answers, "ABANDONED_AFTER_SECONDS", 0.1)
    lose_a_proxy_mid_answer(worker_node)

    deadline = time.monotonic() + 5
    while not worker_node.state.engine.closed and time.monotonic() < deadline:
        time.sleep(0.02)

    assert worker_node.state.answers.answers[ID].token_count() < len(WORDS)
    assert worker_node.state.answers.token_count(ID) is None


def test_answer_whose_engine_failed_is_generated_again():
    runs = []

    def generate(query, tokens):
        runs.append(1)
        yield {"tokens": [0], "text": "a"}
        if len(runs) == 1:
            raise EngineUnavailable("down")
        yield {"done": True}

    answers = RunningAnswers(generate)
    assert "done" not in list(answers.stream(ID, None, [], ""))[-1]
    assert answers.token_count(ID) is None
    assert list(answers.stream(ID, None, [], ""))[-1] == {"done": True}
    # A finished answer is kept for a proxy that arrives late
    assert list(answers.stream(ID, None, [], ""))[-1] == {"done": True}
    assert len(runs) == 2


def test_finished_answers_are_forgotten(monkeypatch):
    monkeypatch.setattr(running_answers, "KEEP_FINISHED_SECONDS", -1)
    answers = RunningAnswers(lambda query, tokens: iter_done())

    for i in range(5):
        list(answers.stream(str(i), None, [], ""))

    assert len(answers.answers) <= 2


def iter_done():
    yield {"done": True}


@pytest.mark.parametrize(
    "failures, resumes",
    [
        ([ProxyLost("gone")], [False, True]),
        ([ProxyUnavailable("no worker")], [False, False]),
        ([ProxyLost("gone"), ProxyUnavailable("is the worker")], [False, True, True]),
    ],
)
def test_gateway_passes_the_same_request_to_another_proxy(
    monkeypatch, failures, resumes
):
    sent, failures = [], list(failures)

    def send(query, url):
        sent.append((url, query["request_id"], query["resume"]))
        if failures:
            raise failures.pop(0)
        return "answer"

    monkeypatch.setattr(gateway_router, "send_request", send)
    monkeypatch.setattr(gateway_router, "is_proxy_ready", lambda url: True)

    client_query = {"text": "hi", "request_id": "stolen", "resume": True}
    answer = GatewayRouter(["a", "b", "c"]).route_request(client_query)

    assert answer == "answer"
    assert len({url for url, _, _ in sent}) == len(sent)
    assert len({id for _, id, _ in sent}) == 1 and sent[0][1] != "stolen"
    assert [resume for _, _, resume in sent] == resumes


def test_gateway_counts_the_switch_to_the_proxy_that_answered(monkeypatch):
    from t3.gateway import main

    urls = [f"http://p{i}:9000" for i in range(3)]
    failures = [ProxyLost("gone"), ProxyUnavailable("is the worker")]

    def send(query, url):
        if failures:
            raise failures.pop(0)
        return {"answer": "hi"}

    monkeypatch.setenv("GATEWAY_PROXY_URLS", ",".join(urls))
    monkeypatch.setattr(gateway_router, "send_request", send)
    monkeypatch.setattr(gateway_router, "is_proxy_ready", lambda url: True)
    ok = ("t3_gateway_requests_total", {"outcome": "ok"})
    before = REGISTRY.get_sample_value(*ok)

    with TestClient(main.app) as client:
        assert client.post("/query", json={"text": "hi"}).status_code == 200
        assert "t3_gateway_requests_total" in client.get("/metrics").text

    switch = {"from_node": "p0", "to_node": "p2"}
    assert REGISTRY.get_sample_value("t3_gateway_proxy_switches_total", switch) == 1
    assert REGISTRY.get_sample_value(*ok) == before + 1


def test_gateway_gives_up_after_every_proxy_and_never_retries_a_real_error(
    monkeypatch,
):
    tried = []
    monkeypatch.setattr(gateway_router, "is_proxy_ready", lambda url: True)

    def send(error):
        def fail(query, url):
            tried.append(url)
            raise error

        return fail

    monkeypatch.setattr(gateway_router, "send_request", send(ProxyLost("gone")))
    with pytest.raises(ProxyLost):
        GatewayRouter(["a", "b"]).route_request({"text": "hi"})
    assert sorted(tried) == ["a", "b"]

    tried.clear()
    monkeypatch.setattr(gateway_router, "send_request", send(ProxyRequestError("502")))
    with pytest.raises(ProxyRequestError):
        GatewayRouter(["a", "b"]).route_request({"text": "hi"})
    assert len(tried) == 1
