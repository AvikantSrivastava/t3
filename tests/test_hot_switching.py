import json

import pytest

from t3.routing.application.route_request import route_request
from t3.routing.domain.token_log import TokenLog
from t3.routing.infrastructure import inference_client
from t3.routing.infrastructure.inference_client import (
    EngineClient,
    WorkerLost,
    WorkerRequestError,
    read_segment,
)

WORDS = ["zero", " one", " two", " three", " four"]


def worker(id, processing=0, model_type="large"):
    return {
        "id": id,
        "model_type": model_type,
        "url": f"http://{id}",
        "healthy": True,
        "processing": processing,
        "deferred": 0,
    }


class StubEngine:
    def __init__(self, crash_after=None, restorable=True):
        self.crash_after = crash_after or {}
        self.restorable = restorable
        self.restores = []
        self.resumed_from = []

    def prompt(self, worker, text):
        return text

    def generate(self, worker, prompt, log):
        self.resumed_from.append((worker["id"], list(log.tokens)))
        for i in range(len(log.tokens), len(WORDS)):
            if self.crash_after.get(worker["id"]) == i:
                raise WorkerLost("down")
            log.append([i], WORDS[i])
        return True

    def restore(self, worker, from_node):
        self.restores.append((worker["id"], from_node))
        return self.restorable


def run(engine, workers):
    return route_request(
        "hard", "proxy", lambda: workers, classify=lambda _: "COMPLEX", engine=engine
    )


@pytest.mark.parametrize("restorable", [True, False])
def test_crash_mid_answer_resumes_on_same_model_without_losing_tokens(restorable):
    engine = StubEngine(crash_after={"a": 3}, restorable=restorable)

    result = run(engine, [worker("a"), worker("b", 1), worker("s", 0, "small")])

    assert result.answer == "zero one two three four"
    assert (result.worker, result.failed_workers) == ("b", ["a"])
    assert engine.restores == [("b", "a")]
    assert engine.resumed_from == [("a", []), ("b", [0, 1, 2])]


def test_crash_before_first_token_does_not_restore():
    engine = StubEngine(crash_after={"a": 0})

    assert run(engine, [worker("a"), worker("b", 1)]).worker == "b"
    assert engine.restores == []


def test_every_worker_lost_reports_the_failure():
    with pytest.raises(WorkerLost):
        run(StubEngine(crash_after={"a": 1, "b": 2}), [worker("a"), worker("b", 1)])


def sse(*chunks):
    return [b"data: " + json.dumps(chunk).encode() for chunk in chunks]


def test_segment_drops_half_a_character_when_the_stream_breaks():
    log = TokenLog()
    lines = sse({"tokens": [1], "content": "hi"}, {"tokens": [2], "content": ""})

    with pytest.raises(ValueError):
        read_segment(lines, log)

    assert (log.tokens, log.text) == ([1], "hi")


@pytest.mark.parametrize(
    "stop_type, predicted, finished",
    [("eos", 10, True), ("limit", 256, False), ("limit", 10, True)],
)
def test_segment_continues_only_when_its_token_budget_ran_out(
    stop_type, predicted, finished
):
    lines = sse(
        {"tokens": [1], "content": "hi"},
        {"stop": True, "stop_type": stop_type, "tokens_predicted": predicted},
    )

    assert read_segment(lines, TokenLog()) is finished


def test_answer_hides_reasoning():
    assert TokenLog(text="hmm\n</think>\n\n42").answer() == "42"


def test_rejected_request_is_not_a_lost_worker(monkeypatch):
    class Rejected:
        status_code = 400

    monkeypatch.setattr(inference_client.requests, "post", lambda *a, **k: Rejected())

    with pytest.raises(WorkerRequestError) as caught:
        EngineClient().prompt(worker("a"), "hi")

    assert not isinstance(caught.value, WorkerLost)
