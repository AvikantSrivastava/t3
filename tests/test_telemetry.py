import json
from dataclasses import replace

from fastapi.testclient import TestClient
from test_agent_app import BASE
from test_hot_switching import StubWorkers, worker

from t3.agent.app import create_app
from t3.devtools.collector import Cluster, container_samples


def test_proxy_metrics_count_answers_hot_switches_and_errors(monkeypatch):
    app = create_app(
        replace(BASE, routing_enabled=True), classify=lambda text: "COMPLEX"
    )

    with TestClient(app) as client:
        monkeypatch.setattr(
            app.state.agent, "fresh_workers", lambda: [worker("a"), worker("b", 1)]
        )

        app.state.workers = StubWorkers({"a": 3})
        assert client.post("/route", json={"text": "hi"}).status_code == 200

        app.state.workers = StubWorkers({"a": 0, "b": 0})
        assert client.post("/route", json={"text": "hi"}).status_code == 502

        metrics = client.get("/metrics").text.splitlines()

    for line in (
        't3_requests_total{complexity="COMPLEX",model_type="large",outcome="ok"} 1.0',
        't3_requests_total{complexity="",model_type="",outcome="error"} 1.0',
        't3_request_latency_seconds_count{model_type="large"} 1.0',
        't3_hot_switches_total{from_node="a",kv_cache="restored",to_node="b"} 1.0',
        "t3_answers_survived_total 1.0",
    ):
        assert line in metrics


def member(status, tokens=None, busy=0):
    metrics = tokens is not None and {
        "requests_processing": busy,
        "requests_deferred": 0,
        "tokens_predicted_total": tokens,
    }
    return {
        "incarnation": 1,
        "status": status,
        "worker": {"model_type": "large", "engine_metrics": metrics or None},
    }


def test_collector_shows_load_then_death_and_drops_silent_observers():
    cluster = Cluster()

    def view(n2_status, now, tokens=0):
        members = {"n1": member("alive", tokens, busy=1), "n2": member(n2_status, 0)}
        cluster.add_view({"node_id": "n1", "members": members}, now)
        return list(cluster.samples(now))

    view("alive", 100)
    lines = view("suspect", 110, tokens=140)
    assert 't3_member_status{observer="n1",member="n2"} 1' in lines
    assert 't3_node_tile{tile="n1 · L",summary="alive · 1 busy · 14 tok/s"} 0' in lines

    view("dead", 120)
    lines = view("dead", 133)
    assert 't3_node_tile{tile="n2 · L",summary="dead · 10 s ago"} 2' in lines

    assert list(cluster.samples(140)) == []


def test_collector_reads_only_t3_containers(tmp_path):
    storage = tmp_path / "containers.json"
    containers = [{"id": "a", "names": ["t3-node"]}, {"id": "b", "names": ["photos"]}]
    storage.write_text(json.dumps(containers))

    for id in "ab":
        cgroup = tmp_path / f"user.slice/u/s/user.slice/libpod-{id}.scope"
        cgroup.mkdir(parents=True)
        (cgroup / "cpu.stat").write_text("usage_usec 2000000\n")
        (cgroup / "memory.stat").write_text("inactive_file 10\n")
        (cgroup / "memory.current").write_text("100\n")

    assert list(container_samples(tmp_path, storage)) == [
        't3_container_cpu_seconds_total{name="t3-node"} 2.0',
        't3_container_memory_bytes{name="t3-node"} 90',
    ]
