import json
import logging

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from t3.routing.application.generate_answer import generate_answer
from t3.routing.domain.query import Query
from t3.routing.infrastructure.engine_client import EngineUnavailable, RequestRejected

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_TOKENS = 32768


class Message(BaseModel):
    role: str = Field(max_length=32)
    content: str = Field(min_length=1, max_length=65536)


class GenerateInput(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=1024)
    max_tokens: int = Field(default=8192, ge=1, le=MAX_TOKENS)
    thinking: bool = True
    tokens: list[int] = Field(default=[], max_length=MAX_TOKENS)

    def query(self):

        return Query(
            [message.model_dump() for message in self.messages],
            self.max_tokens,
            self.thinking,
        )


@router.post("/generate")
def generate(payload: GenerateInput, request: Request):

    app_state = request.app.state

    def lines():

        try:
            for chunk in generate_answer(
                payload.query(),
                payload.tokens,
                app_state.engine,
                app_state.save_checkpoint,
            ):
                yield json.dumps(chunk) + "\n"

        except RequestRejected as exc:
            yield json.dumps({"error": str(exc)}) + "\n"

        except EngineUnavailable as exc:
            logger.warning(str(exc))

    return StreamingResponse(lines(), media_type="application/x-ndjson")
