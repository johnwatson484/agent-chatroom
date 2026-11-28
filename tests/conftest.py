import json
from contextlib import asynccontextmanager

import httpx
import pytest

from chatroom.app import create_app
from chatroom.config import Config
from chatroom.ollama import Ollama


@pytest.fixture
def app_factory(tmp_path):
    @asynccontextmanager
    async def make(handler=None, **options):
        async def default_handler(request):
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "qwen3.6:latest"}]})
            body = json.loads(request.content)
            assert body["stream"] is False
            assert body["think"] is False
            return httpx.Response(200, json={"done": True, "message": {"content": "An interesting perspective.", "thinking": "private"}})

        config = Config(root=tmp_path, data_dir=tmp_path / "data", turn_delay=options.pop("turn_delay", 0.01), **options)
        ollama = Ollama(config.ollama_url, config.timeout, transport=httpx.MockTransport(handler or default_handler))
        app = create_app(config, ollama)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                yield app, client

    return make
