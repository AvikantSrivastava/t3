import logging
from dataclasses import dataclass

from t3.routing.domain.heuristic import NoEligibleWorker, select_worker
from t3.routing.domain.token_log import TokenLog
from t3.routing.infrastructure.worker_client import WorkerLost

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RouteResult:
    answer: str
    complexity: str
    worker: str
    model_type: str
    failed_workers: list
    prompt_tokens: int
    cached_tokens: int
    answer_tokens: int
    resumed: bool


def route_request(
    query,
    own_id,
    fresh_workers,
    classify,
    workers,
    request_id,
    resume=False,
    on_hot_switch=lambda *switch: None,
):

    label = classify(query.last_message())
    log = TokenLog()
    failed_ids = []
    last_failure = None
    running_on = workers.find(fresh_workers(), request_id) if resume else None
    resumed = running_on is not None

    if resume:
        logger.warning(
            f"Took over {request_id} from a lost proxy:"
            f" {f'running on {running_on['id']}' if resumed else 'starting again'}"
        )

    while True:
        candidates = [w for w in fresh_workers() if w["id"] not in failed_ids]

        try:
            worker = running_on or select_worker(label, own_id, candidates)
        except NoEligibleWorker as exc:
            raise last_failure or exc

        running_on = None

        logger.info(
            f"Query complexity {label} -> worker {worker['id']} ({worker['model_type']})"
        )

        if log.tokens:
            restored = workers.restore(worker, failed_ids[-1])
            logger.warning(
                f"Hot switch {failed_ids[-1]} -> {worker['id']} after"
                f" {len(log.tokens)} tokens:"
                f" {'checkpoint restored' if restored else 'recomputing'}"
            )
            on_hot_switch(failed_ids[-1], worker["id"], restored)

        try:
            usage = workers.generate(worker, query, log, request_id)
        except WorkerLost as exc:
            logger.warning(str(exc))
            failed_ids.append(worker["id"])
            last_failure = exc
            continue

        return RouteResult(
            answer=log.answer(),
            complexity=label.upper(),
            worker=worker["id"],
            model_type=worker["model_type"],
            failed_workers=failed_ids,
            prompt_tokens=usage["prompt_tokens"],
            cached_tokens=usage["cached_tokens"],
            answer_tokens=len(log.tokens),
            resumed=resumed,
        )
