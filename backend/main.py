"""RendezIA — API de conversation. La logique est dans agent.py."""

from fastapi import FastAPI
from pydantic import BaseModel, Field

import agent

app = FastAPI(title="RendezIA")


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str = Field(min_length=1, max_length=100)


class ChatResponse(BaseModel):
    reply: str


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest) -> ChatResponse:
    return ChatResponse(reply=agent.respond(req.session_id, req.message))
