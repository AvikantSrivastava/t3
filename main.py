import hmac
import logging
import time

from contextlib import asynccontextmanager
from threading import Event, Lock, Thread
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request
# This file is responsible for managing the FastAPI application, 
# including its startup and shutdown procedures, as well as handling incoming requests.

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt
)

from classifier_router import load_classifier
from gossip import Gossip
from heuristic_router import NoEligibleWorker
from node_config import engine_address, load_config
from proxy_router import route_request
from worker_client import WorkerRequestError

from worker_manager import (
    initialize_worker,
    update_worker_metrics
)


logger = logging.getLogger(__name__)


# Define the expected worker dictionary structure

class WorkerMetadata(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False
    )

    id: str = Field(min_length=1, max_length=128)
    model_type: Literal["small", "large"]
    url: str = Field(max_length=2048)
    healthy: StrictBool | None
    processing: StrictInt | None = Field(ge=0)
    deferred: StrictInt | None = Field(ge=0)
    observed_at: float | None = Field(ge=0)


# Define the gossip workers list

class GossipSnapshot(BaseModel):

    gossip_workers: list[WorkerMetadata] = Field(
        max_length=256
    )


# Define the incoming query format

class SwimPing(BaseModel):

    members: dict


class SwimPingReq(BaseModel):

    target: str


class RouteInput(BaseModel):

    text: str = Field(
        min_length=1,
        max_length=65536
    )


class NodeState:

    def __init__(self, config):

        self.config = config

        self.proxy_id = config.node_id

        self.worker = initialize_worker(
            config.node_id,
            config.model_type,
            config.url
        )

        self.gossip_workers = []

        self.lock = Lock()

        self.stop = Event()


    # Periodically update local worker metrics

    def refresh_metrics(self):

        while not self.stop.is_set():

            with self.lock:
                worker = self.worker.copy()

            worker = update_worker_metrics(worker)

            with self.lock:
                self.worker = worker

            self.stop.wait(
                self.config.metrics_interval
            )


    # Retrieve current local worker metadata

    def local_worker(self):

        with self.lock:
            worker = self.worker.copy()

        if not self.is_fresh(worker):

            worker["healthy"] = False

            worker["processing"] = None

            worker["deferred"] = None

        return worker


    # Check whether worker metrics are outdated

    def is_fresh(self, worker):

        observed_at = worker["observed_at"]

        if observed_at is None:
            return False

        age = time.time() - observed_at

        return -2 <= age <= self.config.metrics_max_age


    # Receive updated gossip workers

    def replace_gossip_workers(self, gossip_workers):

        ids = set()

        for worker in gossip_workers:

            worker["url"] = engine_address(worker["url"])

            if worker["url"] not in self.config.allowed_engine_urls:
                raise ValueError("Worker URL is not configured")

            if worker["id"] in ids:
                raise ValueError("Duplicate worker ID")

            ids.add(worker["id"])

        with self.lock:
            self.gossip_workers = gossip_workers


    # Retrieve workers with fresh metrics

    def routing_snapshot(self):

        gossip_workers = []

        with self.lock:

            for worker in self.gossip_workers:

                if self.is_fresh(worker):

                    gossip_workers.append(worker.copy())

        return gossip_workers


# Application startup and shutdown

@asynccontextmanager
async def lifespan(app):

    config = load_config()

    load_classifier()

    state = NodeState(config)

    app.state.node = state

    poller = Thread(
        target=state.refresh_metrics,
        daemon=True,
        name="local-metrics"
    )

    poller.start()

    gossip = Gossip(state)

    app.state.gossip = gossip

    gossiper = Thread(
        target=gossip.run,
        daemon=True,
        name="gossip"
    )

    gossiper.start()

    try:

        yield

    finally:

        state.stop.set()

        poller.join(timeout=8)

        gossiper.join(timeout=8)


# Initialize FastAPI application

app = FastAPI(
    title="T3 node router",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None
)


# Authenticate internal API requests

def authorize(request, authorization):

    state = request.app.state.node

    expected = "Bearer " + state.config.api_token

    if not authorization or not hmac.compare_digest(
        authorization.encode("utf-8"),
        expected.encode("utf-8")
    ):

        raise HTTPException(
            status_code=401,
            detail="Unauthorized"
        )

    return state


# Check whether the application is running

@app.get("/health")
def health():

    return {"status": "alive"}


# Check whether remote workers are available

@app.get("/ready")
def ready(
    request: Request,
    authorization: str | None = Header(default=None)
):

    state = authorize(request, authorization)

    available = []

    for worker in state.routing_snapshot():

        if (
            worker["id"] != state.proxy_id
            and worker["healthy"]
            and worker["processing"] is not None
            and worker["deferred"] is not None
        ):

            available.append(worker["id"])

    if not available:

        raise HTTPException(
            status_code=503,
            detail="No fresh eligible peers"
        )

    return {
        "status": "ready",
        "available_peers": available
    }


# Return local worker metadata to gossip component

@app.get("/local-worker")
def local_worker(
    request: Request,
    authorization: str | None = Header(default=None)
):

    state = authorize(request, authorization)

    return state.local_worker()


# Receive worker information from gossip component

@app.put("/gossip")
def update_gossip(
    snapshot: GossipSnapshot,
    request: Request,
    authorization: str | None = Header(default=None)
):

    state = authorize(request, authorization)

    gossip_workers = []

    for worker in snapshot.gossip_workers:

        gossip_workers.append(worker.model_dump())

    try:

        state.replace_gossip_workers(gossip_workers)

    except ValueError as exc:

        raise HTTPException(
            status_code=422,
            detail=str(exc)
        ) from exc

    return {"accepted": len(gossip_workers)}


# SWIM: merge the sender's table and reply with ours

@app.post("/swim/ping")
def swim_ping(
    message: SwimPing,
    request: Request,
    authorization: str | None = Header(default=None)
):

    state = authorize(request, authorization)

    gossip = request.app.state.gossip

    try:
        gossip.merge(message.members)
    except (KeyError, TypeError) as exc:
        raise HTTPException(
            status_code=422,
            detail="Malformed gossip table"
        ) from exc

    return {"from": state.proxy_id, "members": gossip.table()}


# SWIM: ping a peer on behalf of another node

@app.post("/swim/ping-req")
def swim_ping_req(
    message: SwimPingReq,
    request: Request,
    authorization: str | None = Header(default=None)
):

    state = authorize(request, authorization)

    if message.target not in state.config.peer_router_urls:
        raise HTTPException(
            status_code=422,
            detail="Unknown peer"
        )

    return {"ok": request.app.state.gossip.send_ping(message.target)}


# Receive incoming query from gateway

@app.post("/route")
def route(
    payload: RouteInput,
    request: Request,
    authorization: str | None = Header(default=None)
):

    state = authorize(request, authorization)

    text = payload.text

    if not text.strip():

        raise HTTPException(
            status_code=422,
            detail="Query must not be blank"
        )

    proxy_id = state.proxy_id

    gossip_workers = state.routing_snapshot()

    if not gossip_workers:

        raise HTTPException(
            status_code=503,
            detail="No fresh gossip snapshot"
        )

    try:

        answer = route_request(
            text,
            proxy_id,
            gossip_workers
        )

    except NoEligibleWorker as exc:

        raise HTTPException(
            status_code=503,
            detail=str(exc)
        ) from exc

    except WorkerRequestError as exc:

        logger.warning(
            "Worker inference failed on proxy %s",
            proxy_id
        )

        raise HTTPException(
            status_code=502,
            detail=str(exc)
        ) from exc

    return {"answer": answer}