import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from .agents import DEFAULT_AGENT_IDS, PERSONALITIES, select_agents
from .config import Config
from .engine import Engine, SessionConflict
from .ollama import Ollama, OllamaError
from .store import Store


class StartSession(BaseModel):
    topic: str = Field(min_length=1, max_length=2000)
    tone: str = Field(default="", max_length=8000)
    model: str = Field(min_length=1, max_length=200)
    agent_ids: list[str] = Field(min_length=2, max_length=len(PERSONALITIES))

    @field_validator("agent_ids")
    @classmethod
    def valid_agents(cls, value):
        select_agents(value)
        return value


def create_app(config: Config | None = None, ollama: Ollama | None = None) -> FastAPI:
    config = config or Config.from_env()

    @asynccontextmanager
    async def lifespan(app):
        store = Store(config.database)
        client = ollama or Ollama(config.ollama_url, config.timeout)
        app.state.engine = Engine(config, store, client)
        try:
            yield
        finally:
            await app.state.engine.shutdown()
            await client.close()
            store.close()

    app = FastAPI(title="Common Room", lifespan=lifespan)
    static = Path(__file__).parent / "static"

    @app.exception_handler(SessionConflict)
    async def conflict_handler(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(OllamaError)
    async def ollama_handler(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=503)

    def find(sid: str) -> Engine:
        engine = app.state.engine
        try:
            engine.store.get(sid)
        except KeyError:
            raise HTTPException(404, "Session not found") from None
        return engine

    @app.get("/")
    async def index():
        return FileResponse(static / "index.html")

    @app.get("/api/config")
    async def configuration():
        engine = app.state.engine
        return {
            "active_id": engine.active_id, "ollama_url": config.ollama_url,
            "agents": [{key: agent[key] for key in ("id", "name", "role", "color")} for agent in PERSONALITIES],
            "default_agent_ids": DEFAULT_AGENT_IDS,
        }

    @app.get("/api/models")
    async def models():
        names = await app.state.engine.ollama.models()
        matching = [name for name in names if name.split(":")[0].lower() == "qwen3.6"]
        preferred = next((name for name in matching if name.lower() in {"qwen3.6", "qwen3.6:latest"}),
                         next(iter(matching), None))
        return {"models": names, "preferred": preferred}

    @app.get("/api/sessions")
    async def sessions():
        return {"sessions": app.state.engine.store.sessions(), "active_id": app.state.engine.active_id}

    @app.post("/api/sessions", status_code=201)
    async def new_session():
        return await app.state.engine.new_session()

    @app.get("/api/sessions/{sid}")
    async def session(sid: str):
        return find(sid).snapshot(sid)

    @app.post("/api/sessions/{sid}/start")
    async def start(sid: str, body: StartSession):
        engine = find(sid)
        if not body.topic.strip() or not body.model.strip():
            raise HTTPException(422, "Enter a topic and select a model.")
        await engine.start(sid, body.topic.strip(), body.model.strip(), body.agent_ids, body.tone.strip())
        return engine.snapshot(sid)

    @app.post("/api/sessions/{sid}/{action}")
    async def control(sid: str, action: str):
        if action not in {"pause", "resume", "stop"}:
            raise HTTPException(404, "Unknown action")
        engine = find(sid)
        await engine.control(sid, action)
        return engine.snapshot(sid)

    @app.get("/api/sessions/{sid}/events")
    async def events(sid: str, request: Request):
        engine = find(sid)

        async def updates():
            revision, last_message, initial = -1, 0, True
            while not await request.is_disconnected():
                if revision != engine.revision:
                    revision = engine.revision
                    snapshot = engine.snapshot(sid, last_message)
                    if snapshot["messages"]:
                        last_message = snapshot["messages"][-1]["id"]
                    event = "snapshot" if initial else "update"
                    initial = False
                    yield f"event: {event}\ndata: {json.dumps(snapshot)}\n\n"
                try:
                    async with engine.changed:
                        await asyncio.wait_for(engine.changed.wait_for(lambda: engine.revision != revision), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"

        return StreamingResponse(updates(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    app.mount("/static", StaticFiles(directory=static), name="static")
    return app
