from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from t3.checkpointing.domain.checkpoint import BlobNotFound, CheckpointError

router = APIRouter(prefix="/checkpoints")


class RestoreInput(BaseModel):
    # Restore another node's checkpoint, e.g. to take over from a dead peer
    node: str | None = Field(default=None, max_length=128)
    slot: int | None = Field(default=None, ge=0)


def run(call, *args):

    try:
        return call(*args)
    except BlobNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CheckpointError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/slots")
def engine_slots(request: Request):

    return run(request.app.state.checkpoints.slots.list_slots)


@router.post("/slots/{slot_id}")
def checkpoint_slot(slot_id: int, request: Request):

    return run(request.app.state.checkpoints.checkpoint, slot_id)


@router.post("/slots/{slot_id}/restore")
def restore_slot(slot_id: int, payload: RestoreInput, request: Request):

    return run(
        request.app.state.checkpoints.restore, slot_id, payload.node, payload.slot
    )
