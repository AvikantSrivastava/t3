"""SWIM endpoints, plus read-only views of membership for operators."""

import logging
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from t3.agent.http.deps import State

logger = logging.getLogger(__name__)

router = APIRouter()


class WorkerMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    id: str = Field(min_length=1, max_length=128)
    model_type: Literal["small", "large"]
    url: str = Field(max_length=2048)
    healthy: StrictBool | None
    processing: StrictInt | None = Field(ge=0)
    deferred: StrictInt | None = Field(ge=0)
    observed_at: float | None = Field(ge=0)


class GossipSnapshot(BaseModel):
    gossip_workers: list[WorkerMetadata] = Field(max_length=256)


class SwimPing(BaseModel):
    sender: str | None = Field(default=None, alias="from", max_length=128)
    members: dict


class SwimPingReq(BaseModel):
    target: str


# SWIM: merge the sender's table and reply with ours


@router.post("/swim/ping")
def swim_ping(message: SwimPing, request: Request, state: State):

    gossip = request.app.state.gossip

    logger.debug(f"Ping from {message.sender or 'unknown'}")

    try:
        gossip.merge(message.members, source=message.sender)
    except (KeyError, TypeError) as exc:
        raise HTTPException(status_code=422, detail="Malformed gossip table") from exc

    return {"from": state.proxy_id, "members": gossip.table()}


# SWIM: ping a peer on behalf of another node


@router.post("/swim/ping-req")
def swim_ping_req(message: SwimPingReq, request: Request, state: State):

    if message.target not in state.config.peer_router_urls:
        raise HTTPException(status_code=422, detail="Unknown peer")

    gossip = request.app.state.gossip

    ok = gossip.send_ping(message.target)

    target = gossip.membership.name_for(message.target)

    logger.info(f"Ping-req: pinged {target} for a peer: {'ok' if ok else 'FAILED'}")

    return {"ok": ok}


# This agent's view of the cluster, with alive/suspect/dead status


@router.get("/swim/members")
def swim_members(request: Request, state: State):

    gossip = request.app.state.gossip

    return {
        "node_id": state.proxy_id,
        "incarnation": gossip.membership.incarnation,
        "members": gossip.table(),
    }


@router.get("/local-worker")
def local_worker(state: State):

    return state.local_worker()


# Replace the worker snapshot by hand (the gossip loop overwrites it
# on its next round)


@router.put("/gossip")
def update_gossip(snapshot: GossipSnapshot, state: State):

    gossip_workers = [w.model_dump() for w in snapshot.gossip_workers]

    try:
        state.replace_gossip_workers(gossip_workers)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {"accepted": len(gossip_workers)}
