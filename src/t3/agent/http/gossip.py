import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from t3.agent.http.deps import State

logger = logging.getLogger(__name__)

router = APIRouter()


class SwimPing(BaseModel):
    sender: str | None = Field(default=None, alias="from", max_length=128)
    members: dict


class SwimPingReq(BaseModel):
    target: str


@router.post("/swim/ping")
def swim_ping(message: SwimPing, request: Request, state: State):

    gossip = request.app.state.gossip

    logger.debug(f"Ping from {message.sender or 'unknown'}")

    try:
        gossip.merge(message.members, source=message.sender)
    except (KeyError, TypeError) as exc:
        raise HTTPException(status_code=422, detail="Malformed gossip table") from exc

    return {"from": state.node_id, "members": gossip.table()}


@router.post("/swim/ping-req")
def swim_ping_req(message: SwimPingReq, request: Request):

    gossip = request.app.state.gossip

    if message.target not in gossip.peer_urls():
        raise HTTPException(status_code=422, detail="Unknown peer")

    ok = gossip.send_ping(message.target)
    target = gossip.membership.node_id_for(message.target)

    logger.info(f"Ping-req: pinged {target} for a peer: {'ok' if ok else 'FAILED'}")

    return {"ok": ok}


@router.get("/swim/members")
def swim_members(request: Request, state: State):

    gossip = request.app.state.gossip

    return {
        "node_id": state.node_id,
        "incarnation": gossip.membership.incarnation,
        "members": gossip.table(),
    }
