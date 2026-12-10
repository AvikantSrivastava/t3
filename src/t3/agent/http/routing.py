import logging
import time
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from t3.agent.http.deps import State
from t3.agent.http.generation import (
    MAX_TOKENS,
    Message,
    RequestId,
    new_request_id,
)
from t3.routing.application.route_request import route_request
from t3.routing.domain.heuristic import NoEligibleWorker
from t3.routing.domain.query import Query
from t3.routing.domain.worker import is_routable
from t3.routing.infrastructure.worker_client import WorkerRequestError

logger = logging.getLogger(__name__)

router = APIRouter()


class RouteInput(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=65536)
    messages: list[Message] | None = Field(default=None, min_length=1, max_length=1024)
    max_tokens: int = Field(default=8192, ge=1, le=MAX_TOKENS)
    thinking: bool = True
    request_id: RequestId = Field(default_factory=new_request_id)
    # The gateway lost the proxy that had this request
    resume: bool = False

    @model_validator(mode="after")
    def require_one_input(self):

        if (self.text is None) == (self.messages is None):
            raise ValueError("Send either text or messages")

        return self

    def query(self):

        if self.messages is None:
            messages = [{"role": "user", "content": self.text}]
        else:
            messages = [message.model_dump() for message in self.messages]

        return Query(messages, self.max_tokens, self.thinking)


@router.get("/ready")
def ready(state: State):

    available_peers = [
        worker["id"]
        for worker in state.fresh_workers()
        if is_routable(worker, state.node_id)
    ]

    if not available_peers:
        raise HTTPException(status_code=503, detail="No fresh eligible peers")

    return {"status": "ready", "available_peers": available_peers}


@router.post("/route")
def route(payload: RouteInput, request: Request, state: State):

    query = payload.query()

    if not query.last_message().strip():
        raise HTTPException(status_code=422, detail="Query must not be blank")

    if not state.fresh_workers():
        raise HTTPException(status_code=503, detail="No fresh gossip snapshot")

    # A node never holds both the token log and the KV cache of one request
    answers = request.app.state.answers

    if payload.resume and answers.token_count(payload.request_id) is not None:
        raise HTTPException(status_code=503, detail="This node is the worker")

    telemetry = request.app.state.telemetry
    hot_switches = []

    def on_hot_switch(*switch):

        hot_switches.append(switch)
        telemetry.hot_switch(*switch)

    started = time.perf_counter()

    try:
        with (
            telemetry.in_flight.track_inprogress(),
            telemetry.requests.labels("error", "", "").count_exceptions(),
        ):
            result = route_request(
                query,
                state.node_id,
                state.fresh_workers,
                classify=request.app.state.classify,
                workers=request.app.state.workers,
                on_hot_switch=on_hot_switch,
                request_id=payload.request_id,
                resume=payload.resume,
            )

    except NoEligibleWorker as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except WorkerRequestError as exc:
        logger.warning(f"Worker inference failed on proxy {state.node_id}")
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if payload.resume:
        telemetry.proxy_switches.labels(
            "resumed" if result.resumed else "restarted"
        ).inc()

    survived = payload.resume or bool(hot_switches)
    telemetry.answered(result, time.perf_counter() - started, survived)

    return {**asdict(result), "proxy": state.node_id}
