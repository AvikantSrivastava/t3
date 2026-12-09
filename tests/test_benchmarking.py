import json
import random
import threading

import pytest

from t3.benchmarking import analysis, loadgen, workload
from t3.benchmarking.clients import engine_chat, parse_sse_line
from t3.benchmarking.config import load_cluster
from t3.benchmarking.results import Run, read_jsonl

CONFIG = """
[cluster]
gateway = "http://gw:7000/"
prometheus = "http://prom:9090"
runtime = "podman"

[[nodes]]
id = "node-1"
model_type = "small"
engine = "http://e1:8000/"
agent = "http://a1:9000"
container = "c1"

[[nodes]]
id = "node-2"
engine = "http://e2:8000"
agent = "http://a2:9000"
"""


@pytest.fixture
def cluster(tmp_path):

    path = tmp_path / "bench.toml"
    path.write_text(CONFIG.replace('runtime = "podman"', f'runtime = "podman"\nresults_dir = "{tmp_path}/results"'))
    return load_cluster(path)


def test_config_strips_urls_and_defaults(cluster):

    assert cluster.gateway == "http://gw:7000"
    assert cluster.node("node-1").engine == "http://e1:8000"
    assert cluster.node("node-2").model_type == "large"
    assert cluster.node("node-2").container is None
    assert [n.id for n in cluster.pick(model_type="small")] == ["node-1"]

    with pytest.raises(SystemExit):
        cluster.pick(["node-9"])


def test_percentile_interpolates():

    assert analysis.percentile([], 50) is None
    assert analysis.percentile([3], 99) == 3
    assert analysis.percentile([1, 2, 3, 4], 50) == 2.5
    assert analysis.percentile([None, 1, 2, 3, 4, 5], 100) == 5


def test_summarize_counts_goodput_and_workers():

    records = [
        {"status": "ok", "sent_at": 0, "done_at": 1, "latency_s": 1, "worker": "a", "output_tokens": 10},
        {"status": "ok", "sent_at": 1, "done_at": 4, "latency_s": 3, "worker": "b", "output_tokens": 10},
        {"status": "http_502", "sent_at": 2, "done_at": 4, "latency_s": 2},
    ]
    s = analysis.summarize(records, slo_s=2)

    assert (s["requests"], s["ok"], s["errors"]) == (3, 2, 1)
    assert s["window_s"] == 4
    assert s["throughput_rps"] == 0.5
    assert s["goodput_rps"] == 0.25
    assert s["output_tokens_per_s"] == 5
    assert s["by_worker"] == {"a": 1, "b": 1}
    assert s["status_counts"] == {"ok": 2, "http_502": 1}


def test_detection_times_per_observer():

    events = [{"t": 100, "kind": "kill", "node": "n3"}, {"t": 110, "kind": "start", "node": "n3"}]
    membership = [
        {"t": 50, "observer": "n1", "member": "n3", "status": "alive", "incarnation": 0, "healthy": True},
        {"t": 101, "observer": "n1", "member": "n3", "status": "suspect", "incarnation": 0, "healthy": True},
        {"t": 104, "observer": "n1", "member": "n3", "status": "dead", "incarnation": 0, "healthy": True},
        {"t": 102, "observer": "n2", "member": "n3", "status": "dead", "incarnation": 0, "healthy": True},
        {"t": 113, "observer": "n1", "member": "n3", "status": "alive", "incarnation": 1, "healthy": False},
        {"t": 140, "observer": "n1", "member": "n3", "status": "alive", "incarnation": 1, "healthy": True},
        {"t": 101, "observer": "n3", "member": "n3", "status": "unreachable", "incarnation": None, "healthy": None},
    ]
    rows = {r["observer"]: r for r in analysis.detection_times(events, membership)}

    assert set(rows) == {"n1", "n2"}
    assert rows["n1"]["suspect_s"] == 1 and rows["n1"]["dead_s"] == 4
    assert rows["n1"]["rejoin_s"] == 3 and rows["n1"]["routable_s"] == 30
    assert rows["n2"]["suspect_s"] is None and rows["n2"]["dead_s"] == 2


def test_failure_window_finds_errors_and_recovery():

    records = [{"sent_at": t, "status": "ok", "latency_s": 1.0} for t in range(0, 50)]
    records += [{"sent_at": 50 + t, "status": "error", "latency_s": 0.1} for t in range(3)]
    records += [{"sent_at": 53 + t, "status": "ok", "latency_s": 3.0} for t in range(7)]
    records += [{"sent_at": 60 + t, "status": "ok", "latency_s": 1.1} for t in range(20)]
    out = analysis.failure_window(records, kill_t=50, bucket_s=5)

    assert out["errors_after_kill"] == 3
    assert out["first_error_s"] == 0 and out["last_error_s"] == 2
    assert out["recovered_s"] == 10


def test_poisson_offsets_rate():

    offsets = loadgen.poisson_offsets(5, 2000, random.Random(1))

    assert all(0 <= a < b < 2000 for a, b in zip(offsets, offsets[1:]))
    assert len(offsets) / 2000 == pytest.approx(5, rel=0.05)


def test_parse_sse_line():

    assert parse_sse_line(b'data: {"a": 1}') == {"a": 1}
    assert parse_sse_line("data: [DONE]") is None
    assert parse_sse_line(": keep-alive") is None


def test_closed_loop_bounds_concurrency(cluster):

    run = Run(cluster.results_dir, "test", cluster, {})
    recorder = loadgen.Recorder(run)
    lock, current, peak = threading.Lock(), [0], [0]

    def send(item, fields):
        with lock:
            current[0] += 1
            peak[0] = max(peak[0], current[0])
        threading.Event().wait(0.01)
        with lock:
            current[0] -= 1
        return {**fields, "status": "ok", "sent_at": 0, "done_at": 0, "latency_s": 0.01}

    items = loadgen.cycle_items([{"id": "a"}, {"id": "b"}])
    records = loadgen.closed_loop(send, items, concurrency=3, requests=20, recorder=recorder)
    run.finish()

    assert len(records) == 20
    assert peak[0] <= 3
    lines = read_jsonl(run.dir / "requests.jsonl")
    assert sorted(r["seq"] for r in lines) == list(range(20))
    assert {r["prompt_id"] for r in lines} == {"a", "b"}


def test_open_loop_records_harness_errors(cluster):

    run = Run(cluster.results_dir, "test", cluster, {}, tag="t")
    recorder = loadgen.Recorder(run)

    def send(item, fields):
        if item["id"] == "bad":
            raise RuntimeError("boom")
        return {**fields, "status": "ok"}

    items = iter([{"id": "ok"}, {"id": "bad"}] * 100)
    records = loadgen.open_loop(send, items, rate=200, duration=0.2, recorder=recorder, seed=3)
    run.finish()

    assert records
    assert any("harness: RuntimeError" in (r.get("error") or "") for r in records)
    assert all("scheduled_at" in r for r in records)
    assert json.loads((run.dir / "manifest.json").read_text())["finished_at"]


def test_fixed_length_set_cuts_and_stitches(monkeypatch):

    # Whitespace "tokenizer": one token per word
    monkeypatch.setattr(workload, "tokenize", lambda engine, text: text.split())
    monkeypatch.setattr(workload, "detokenize", lambda engine, tokens: " ".join(tokens))

    pool = [
        {"id": "long", "text": " ".join(["w"] * 30), "tokens": 30},
        {"id": "short1", "text": "a b c", "tokens": 3},
        {"id": "short2", "text": "d e f g", "tokens": 4},
    ]
    rows = workload.fixed_length_set(pool, "http://engine", 10, 3)

    assert len(rows) == 3
    assert all(r["tokens"] == 10 and len(r["text"].split()) == 10 for r in rows)
    assert [r["stitched"] for r in rows] == [False, True, True]
    assert rows[0]["source_ids"] == ["long"]


def test_engine_chat_streams_from_fake_engine(tmp_path):

    from t3.devtools.fake_engine import make_server

    server = make_server("127.0.0.1", 0, "fake", tmp_path, 1)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"

    try:
        streamed = engine_chat(url, "hello there", target="engine:fake", keep_text=True,
                               record={"experiment": "e1"})
        plain = engine_chat(url, "hello there", target="engine:fake", stream=False)
    finally:
        server.shutdown()

    assert streamed["status"] == "ok" and streamed["experiment"] == "e1"
    assert streamed["ttft_s"] is not None and streamed["ttft_s"] <= streamed["latency_s"]
    assert streamed["output_tokens"] == len(streamed["answer"].split())
    assert plain["status"] == "ok" and plain["answer_chars"] > 0


def test_engine_chat_reports_connection_errors():

    record = engine_chat("http://127.0.0.1:9", "x", target="engine:none", timeout=1)

    assert record["status"] == "error"
    assert "ConnectionError" in record["error"]


def test_report_builds_from_runs(cluster, tmp_path):

    from t3.benchmarking.report import build

    e3 = Run(cluster.results_dir, "e3", cluster, {"target": "t3"})
    e3.write_json("summary.json", [
        {"rate": r, "requests": 10, "ok": 10, "errors": 0, "error_rate": 0.0,
         "throughput_rps": r, "goodput_rps": r, "latency_p50_s": 1.0 * r,
         "latency_p95_s": 2.0 * r, "latency_p99_s": 3.0 * r, "slo_s": 30, "by_worker": {"node-1": 10}}
        for r in (0.5, 1, 2)
    ])
    e3.finish()

    e6 = Run(cluster.results_dir, "e6", cluster, {})
    e6.write_json("summary.json", [
        {"prompt_tokens": n, "runs": 3, "cold_prompt_s": n / 1000, "warm_prompt_s": 0.01,
         "via_s": 0.2, "checkpoint_s": 0.1, "restore_s": 0.05, "blob_mb": n / 10,
         "end_to_end_speedup": n / 500, "prefill_speedup": n / 10, "break_even_gbps": 2.0}
        for n in (256, 1024)
    ])
    e6.finish()

    report = build([e3.dir, e6.dir], tmp_path / "report")
    text = report.read_text()

    assert "## E3" in text and "## E6" in text
    assert (tmp_path / "report" / "e3.png").exists()
