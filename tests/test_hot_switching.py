import json

import pytest

from t3.checkpointing.application.checkpoint_service import CheckpointService
from t3.checkpointing.infrastructure.memory_store import InMemoryBlobStore
from t3.routing.application import generate_answer as generation
from t3.routing.application.generate_answer import generate_answer
from t3.routing.application.route_request import route_request
from t3.routing.domain.query import Query
from t3.routing.domain.token_log import TokenLog
from t3.routing.infrastructure import engine_client
from t3.routing.infrastructure.engine_client import (
    EngineClient,
    RequestRejected,
    read_segment,
)
from t3.routing.infrastructure.worker_client import WorkerLost

WORDS = ["zero", " one", " two", " three", " four"]
QUERY = Query([{"role": "user", "content": "hard"}], max_tokens=100, thinking=True)


def worker(id, processing=0, model_type="large"):
    return {
        "id": id,
        "model_type": model_type,
        "url": f"http://{id}",
        "healthy": True,
        "processing": processing,
        "deferred": 0,
    }


class StubWorkers:
    def __init__(self, crash_after, restorable=True):
        self.crash_after = crash_after
        self.restorable = restorable
        self.restores = []
        self.resumed_from = []

    def generate(self, worker, query, log, request_id):
        self.resumed_from.append((worker["id"], list(log.tokens)))
        for i in range(len(log.tokens), len(WORDS)):
            if self.crash_after.get(worker["id"]) == i:
                raise WorkerLost("down")
            log.append([i], WORDS[i])
        return {"prompt_tokens": 7, "cached_tokens": 5}

    def restore(self, worker, from_node):
        self.restores.append((worker["id"], from_node))
        return self.restorable


def run(workers, fleet):
    return route_request(
        QUERY, "proxy", lambda: fleet, classify=lambda _: "COMPLEX", workers=workers,
        request_id="r"
    )


@pytest.mark.parametrize("restorable", [True, False])
def test_crash_mid_answer_resumes_on_same_model_without_losing_tokens(restorable):
    workers = StubWorkers({"a": 3}, restorable)

    result = run(workers, [worker("a"), worker("b", 1), worker("s", 0, "small")])

    assert result.answer == "zero one two three four"
    assert (result.worker, result.failed_workers) == ("b", ["a"])
    assert (result.answer_tokens, result.cached_tokens) == (5, 5)
    assert workers.restores == [("b", "a")]
    assert workers.resumed_from == [("a", []), ("b", [0, 1, 2])]


def test_crash_before_first_token_does_not_restore():
    workers = StubWorkers({"a": 0})

    assert run(workers, [worker("a"), worker("b", 1)]).worker == "b"
    assert workers.restores == []


def test_every_worker_lost_reports_the_failure():
    with pytest.raises(WorkerLost):
        run(StubWorkers({"a": 1, "b": 2}), [worker("a"), worker("b", 1)])


class StubEngine:
    def __init__(self, total):
        self.total = total
        self.segments = []

    def prompt(self, messages, thinking):
        return "prompt"

    def segment(self, prompt, tokens, limit):
        start = len(tokens)
        self.segments.append((start, limit))
        end = min(start + limit, self.total)
        for token in range(start, end):
            yield {"tokens": [token], "text": "x"}
        yield {
            "finished": end == self.total,
            "usage": {"prompt_tokens": 9 + start, "cached_tokens": start},
        }


@pytest.mark.parametrize(
    "logged, max_tokens, segments, saves",
    [
        (0, 100, [(0, 4), (4, 4), (8, 4)], 2),
        (6, 100, [(6, 4)], 0),
        (0, 6, [(0, 4), (4, 2)], 1),
        (6, 6, [], 0),
    ],
)
def test_answer_is_generated_in_segments_with_a_save_between(
    monkeypatch, logged, max_tokens, segments, saves
):
    monkeypatch.setattr(generation, "SEGMENT_TOKENS", 4)
    engine, saved = StubEngine(total=10), []
    query = Query(QUERY.messages, max_tokens, True)

    *chunks, last = generate_answer(
        query, list(range(logged)), engine, lambda: saved.append(1)
    )

    assert [t for c in chunks for t in c["tokens"]] == list(
        range(logged, min(10, max_tokens))
    )
    assert (engine.segments, len(saved)) == (segments, saves)
    assert last["done"]
    assert last["prompt_tokens"] == (9 if segments else 0)


def sse(*chunks):
    return [b"data: " + json.dumps(chunk).encode() for chunk in chunks]


def test_segment_drops_half_a_character_when_the_stream_breaks():
    lines = sse({"tokens": [1], "content": "hi"}, {"tokens": [2], "content": ""})
    received = []

    with pytest.raises(ValueError):
        for chunk in read_segment(lines, 256):
            received.append(chunk)

    assert received == [{"tokens": [1], "text": "hi"}]


@pytest.mark.parametrize(
    "stop_type, predicted, finished",
    [("eos", 10, True), ("limit", 256, False), ("limit", 10, True)],
)
def test_segment_continues_only_when_it_used_its_whole_limit(
    stop_type, predicted, finished
):
    lines = sse({"stop": True, "stop_type": stop_type, "tokens_predicted": predicted})

    assert list(read_segment(lines, 256))[-1]["finished"] is finished


@pytest.mark.parametrize(
    "text", ["hmm\n</think>\n\n42", "<|channel>thought\nhmm<channel|>42", "42"]
)
def test_answer_hides_reasoning(text):
    assert TokenLog(text=text).answer() == "42"


def test_rejected_request_is_not_an_engine_failure(monkeypatch):
    class Rejected:
        status_code = 400

    monkeypatch.setattr(engine_client.requests, "post", lambda *a, **k: Rejected())

    with pytest.raises(RequestRejected):
        EngineClient("http://engine").prompt(QUERY.messages, True)


class Slots:
    def __init__(self, slot_dir, fail=False):
        self.slot_dir = slot_dir
        self.fail = fail
        self.saves = 0

    def save(self, slot_id, filename):
        self.saves += 1
        if not self.fail:
            (self.slot_dir / filename).write_bytes(b"kv")
        return {"n_saved": 1}


def test_background_checkpoint_uploads_and_is_skipped_while_one_is_running(tmp_path):
    slots, blobs = Slots(tmp_path), InMemoryBlobStore()
    service = CheckpointService("n1", slots, blobs, tmp_path)

    with service.slot_operation_lock:
        service.checkpoint_in_background(0)
    assert slots.saves == 0

    service.checkpoint_in_background(0)
    with service.slot_operation_lock:
        blobs.download("n1-slot0.bin", tmp_path / "copy")
    assert (tmp_path / "copy").read_bytes() == b"kv"


def test_failed_background_checkpoint_never_breaks_the_answer(tmp_path):
    service = CheckpointService(
        "n1", Slots(tmp_path, fail=True), InMemoryBlobStore(), tmp_path
    )

    service.checkpoint_in_background(0)

    assert not service.slot_operation_lock.locked()
