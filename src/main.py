"""Internal Agent API entry point."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from pydantic import BaseModel, Field

from src.config import load_settings
from src.rag.chunker import without_overlap
from src.rag.embedder import FastEmbedEmbedder
from src.rag.pg_store import PgStore, open_search_pool
from src.rag.retriever import Retriever
from src.rag.store import Hit

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger(__name__)

SNIPPET_CHARS = 200


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Set up retrieval if it can be; the app starts either way (the CI smoke test has no database)."""
    app.state.retriever = None
    pool = None
    try:
        settings = load_settings()
        if settings.database_url is None:
            log.warning("DATABASE_URL is not set: chat answers without sources")
        else:
            embedder = FastEmbedEmbedder(settings.embedding_model, settings.embedding_cache_dir)
            pool = open_search_pool(settings.database_url)  # opened last: nothing to close if the model fails
            app.state.retriever = Retriever(embedder, PgStore(pool), settings.top_k)
            log.info("retrieval ready: model %s, top_k %d", settings.embedding_model, settings.top_k)
    except Exception:
        log.exception("retrieval setup failed: chat answers without sources")
    yield
    app.state.retriever = None
    if pool is not None:
        pool.close()


app = FastAPI(title="Internal Agent", lifespan=lifespan)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)


class SourceOut(BaseModel):
    title: str
    s3_key: str
    chunk_index: int
    distance: float  # cosine distance: lower is closer; the nearest chunks come back even when nothing is relevant
    snippet: str  # the first SNIPPET_CHARS characters of the chunk


class ChatResponse(BaseModel):
    reply: str
    sources: list[SourceOut] = Field(default_factory=list)


def retrieve(retriever: Retriever | None, message: str) -> list[Hit]:
    """The one place retrieval may fail: the error is logged and chat answers without sources."""
    if retriever is None:
        return []
    try:
        return retriever.search(message)
    except Exception:
        log.exception("retrieval failed: answering without sources")
        return []


@app.get("/api/health")
def health() -> dict[str, str]:
    """Health check used by the CI smoke test and the CodeDeploy ValidateService hook."""
    return {"status": "ok"}


@app.post("/api/chat")
def chat(req: ChatRequest, request: Request) -> ChatResponse:
    """Echo the message (a placeholder until the agent answers it) with the chunks retrieved for it."""
    hits = retrieve(getattr(request.app.state, "retriever", None), req.message)
    return ChatResponse(
        reply=f"Received: {req.message}",
        sources=[
            SourceOut(title=h.title, s3_key=h.s3_key, chunk_index=h.chunk_index,
                      distance=h.distance, snippet=without_overlap(h.content, h.chunk_index)[:SNIPPET_CHARS])
            for h in hits
        ],
    )
