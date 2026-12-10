import json
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from t3.routing.domain.query import Query

router = APIRouter()

MAX_TOKENS = 32768

RequestId = Annotated[str, Field(pattern="^[A-Za-z0-9_-]{1,64}$")]


def new_request_id():

    return uuid4().hex


class Message(BaseModel):
    role: str = Field(max_length=32)
    content: str = Field(min_length=1, max_length=65536)


class GenerateInput(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=1024)
    max_tokens: int = Field(default=8192, ge=1, le=MAX_TOKENS)
    thinking: bool = True
    tokens: list[int] = Field(default=[], max_length=MAX_TOKENS)
    # What the tokens say
    text: str = ""
    request_id: RequestId = Field(default_factory=new_request_id)

    def query(self):

        return Query(
            [message.model_dump() for message in self.messages],
            self.max_tokens,
            self.thinking,
        )


class AnswerStream(StreamingResponse):
    """Stops reading the answer when the proxy disconnects. Starlette leaves the
    generator open, so the answer would look read forever."""

    def __init__(self, chunks):

        self.chunks = chunks
        super().__init__(
            (json.dumps(chunk) + "\n" for chunk in chunks),
            media_type="application/x-ndjson",
        )

    async def stream_response(self, send):

        try:
            await super().stream_response(send)
        finally:
            self.chunks.close()


@router.post("/generate")
def generate(payload: GenerateInput, request: Request):

    chunks = request.app.state.answers.stream(
        payload.request_id, payload.query(), payload.tokens, payload.text
    )

    return AnswerStream(chunks)


@router.get("/generate/{request_id}")
def running_answer(request_id: str, request: Request):

    tokens = request.app.state.answers.token_count(request_id)

    if tokens is None:
        raise HTTPException(status_code=404, detail="No such answer here")

    return {"tokens": tokens}
