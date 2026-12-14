"""Internal Agent API entry point."""

from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="Internal Agent")


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)


class ChatResponse(BaseModel):
    reply: str


@app.get("/api/health")
def health() -> dict[str, str]:
    """Health check used by the CI smoke test and the CodeDeploy ValidateService hook."""
    return {"status": "ok"}


@app.post("/api/chat")
def chat(req: ChatRequest) -> ChatResponse:
    """Echo the user's message back. A placeholder until the agent answers it."""
    return ChatResponse(reply=f"Received: {req.message}")
