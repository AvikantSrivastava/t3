"""KV-cache checkpoint endpoints. Mounted only when CHECKPOINTING_ENABLED is true."""

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from t3.agent.http.deps import State
from t3.checkpointing.application.checkpoint_service import CheckpointNotFound
from t3.checkpointing.infrastructure.llama_slots import SlotRequestError

router = APIRouter(prefix="/checkpoints")


class RestoreInput(BaseModel):

    # Omit to restore this slot's latest checkpoint
    filename: str | None = Field(default=None, max_length=255)


@router.get("")
def list_checkpoints(request: Request, state: State):

    service = request.app.state.checkpoints

    return [asdict(c) for c in service.list()]


@router.post("/slots/{slot_id}")
def checkpoint_slot(slot_id: int, request: Request, state: State):

    try:
        checkpoint = request.app.state.checkpoints.checkpoint(slot_id)
    except SlotRequestError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return asdict(checkpoint)


@router.post("/slots/{slot_id}/restore")
def restore_slot(
    slot_id: int,
    payload: RestoreInput,
    request: Request,
    state: State
):

    try:
        return request.app.state.checkpoints.restore(slot_id, payload.filename)
    except CheckpointNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SlotRequestError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
