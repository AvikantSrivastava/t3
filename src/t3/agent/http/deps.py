"""FastAPI dependencies shared by the agent's routers."""

from typing import Annotated

from fastapi import Depends, Request

from t3.agent.state import AgentState


def agent_state(request: Request):

    return request.app.state.agent


State = Annotated[AgentState, Depends(agent_state)]
