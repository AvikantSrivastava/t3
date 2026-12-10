import pytest

from t3.routing.domain.heuristic import NoEligibleWorker, select_worker


def worker(id, model_type="small", processing=0, deferred=0, healthy=True):
    return {
        "id": id,
        "model_type": model_type,
        "url": "http://x",
        "healthy": healthy,
        "processing": processing,
        "deferred": deferred,
        "observed_at": 0.0,
    }


WORKERS = [
    worker("proxy"),
    worker("busy", processing=2, deferred=1),
    worker("idle", processing=0, deferred=1),
    worker("sick", healthy=False),
    worker("big", model_type="large"),
]


def test_picks_least_busy_of_right_type_excluding_proxy():
    assert select_worker("simple", "proxy", WORKERS)["id"] == "idle"
    assert select_worker("REASONING", "proxy", WORKERS)["id"] == "big"


def test_no_eligible_worker():
    with pytest.raises(NoEligibleWorker):
        select_worker("complex", "big", WORKERS)


def test_unknown_label():
    with pytest.raises(ValueError):
        select_worker("weird", "proxy", WORKERS)


def test_equally_busy_workers_share_the_load():
    tied = [{**WORKERS[0], "id": id, "processing": 1, "deferred": 0} for id in "ab"]
    busier = {**tied[0], "id": "c", "processing": 2}

    picks = {
        select_worker("SIMPLE", "proxy", [busier, *tied])["id"] for _ in range(100)
    }

    assert picks == {"a", "b"}
