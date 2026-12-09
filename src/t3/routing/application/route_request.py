import logging
from dataclasses import dataclass

from t3.routing.domain.heuristic import NoEligibleWorker, select_worker
from t3.routing.domain.token_log import TokenLog
from t3.routing.infrastructure.inference_client import WorkerLost

logger = logging.getLogger(__name__)

MAX_ANSWER_TOKENS = 8192


@dataclass(frozen=True)
class RouteResult:
    answer: str
    complexity: str
    worker: str
    model_type: str
    failed_workers: list


def route_request(text, own_id, fresh_workers, classify, engine):

    label = classify(text)
    log = TokenLog()
    prompt = None
    failed_workers = []
    last_failure = None

    while True:
        candidates = [w for w in fresh_workers() if w["id"] not in failed_workers]

        try:
            worker = select_worker(label, own_id, candidates)
        except NoEligibleWorker:
            raise last_failure or NoEligibleWorker("No eligible workers available")

        logger.info(
            f"Query complexity {label} -> worker {worker['id']} ({worker['model_type']})"
        )

        try:
            if log.tokens:
                restored = engine.restore(worker, failed_workers[-1])
                logger.warning(
                    f"Hot switch {failed_workers[-1]} -> {worker['id']} after"
                    f" {len(log.tokens)} tokens:"
                    f" {'checkpoint restored' if restored else 'recomputing'}"
                )

            prompt = prompt or engine.prompt(worker, text)
            finished = False

            while not finished and len(log.tokens) < MAX_ANSWER_TOKENS:
                finished = engine.generate(worker, prompt, log)

        except WorkerLost as exc:
            logger.warning(f"Lost worker {worker['id']}: {exc}")
            failed_workers.append(worker["id"])
            last_failure = exc
            continue

        return RouteResult(
            answer=log.answer(),
            complexity=label.upper(),
            worker=worker["id"],
            model_type=worker["model_type"],
            failed_workers=failed_workers,
        )
