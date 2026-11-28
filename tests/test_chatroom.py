import asyncio
import json

import httpx
import pytest

from chatroom.agents import PERSONALITIES, build_context
from chatroom.config import load_tone
from chatroom.ollama import Ollama, OllamaError
from chatroom.store import Store


async def eventually(predicate, timeout=2):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


async def start(client, sid, **overrides):
    payload = {"topic": "What makes a good city?", "model": "qwen3.6:latest", "agent_count": 3}
    return await client.post(f"/api/sessions/{sid}/start", json=payload | overrides)


async def test_full_session_fairness_controls_and_history(app_factory):
    async with app_factory() as (app, client):
        engine = app.state.engine
        sid = engine.active_id
        assert (await client.get("/")).status_code == 200
        assert (await client.get("/static/app.js")).status_code == 200
        assert (await client.get("/api/models")).json()["preferred"] == "qwen3.6:latest"
        assert (await start(client, sid)).status_code == 200
        await eventually(lambda: len(engine.store.messages(sid)) >= 9)
        assert (await client.post(f"/api/sessions/{sid}/pause")).status_code == 200
        messages = engine.store.messages(sid)
        for offset in range(0, 9, 3):
            assert len({m["agent_id"] for m in messages[offset:offset + 3]}) == 3
        assert all(a["agent_id"] != b["agent_id"] for a, b in zip(messages, messages[1:]))
        assert all(m["content"] == "An interesting perspective." for m in messages)
        await asyncio.sleep(0.04)
        assert len(engine.store.messages(sid)) == len(messages)
        assert (await client.post(f"/api/sessions/{sid}/resume")).status_code == 200
        await eventually(lambda: len(engine.store.messages(sid)) > len(messages))
        assert (await client.post(f"/api/sessions/{sid}/stop")).json()["session"]["status"] == "stopped"
        fresh = (await client.post("/api/sessions")).json()
        assert fresh["session"]["id"] != sid
        assert fresh["messages"] == []
        assert (await client.get(f"/api/sessions/{sid}")).json()["messages"]
        assert (await client.post(f"/api/sessions/{sid}/resume")).status_code == 409
        assert len((await client.get("/api/sessions")).json()["sessions"]) == 2


async def test_tone_is_startup_snapshot_and_agent_prompts_are_distinct(app_factory, tmp_path):
    (tmp_path / "tone.txt").write_text("Speak like friendly pirates.", encoding="utf-8")
    prompts = []

    async def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3.6:latest"}]})
        prompts.append(json.loads(request.content)["messages"])
        return httpx.Response(200, json={"message": {"content": "Ahoy!"}})

    async with app_factory(handler) as (app, client):
        engine = app.state.engine
        (tmp_path / "tone.txt").write_text("Now be formal.", encoding="utf-8")
        await start(client, engine.active_id)
        await eventually(lambda: len(prompts) >= 3)
        await client.post(f"/api/sessions/{engine.active_id}/pause")
        assert len({prompt[0]["content"] for prompt in prompts[:3]}) == 3
        assert all("friendly pirates" in prompt[0]["content"] and "Now be formal" not in prompt[0]["content"] for prompt in prompts)
        assert any("Ahoy!" in message["content"] for message in prompts[1][1:])
        fresh = (await client.post("/api/sessions")).json()
        assert fresh["session"]["tone_loaded"] is True
        assert engine.store.get(engine.active_id)["tone"] == "Speak like friendly pirates."


async def test_default_room_includes_troublemaker_with_tone_and_a_fair_turn(app_factory, tmp_path):
    (tmp_path / "tone.txt").write_text("A conspiratorial midnight gathering.", encoding="utf-8")
    prompts = []

    async def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3.6:latest"}]})
        prompts.append(json.loads(request.content)["messages"][0]["content"])
        return httpx.Response(200, json={"message": {"content": "What if we bend that rule?"}})

    async with app_factory(handler) as (app, client):
        engine = app.state.engine
        sid = engine.active_id
        expected = {"explorer", "skeptic", "pragmatist", "troublemaker"}
        assert {a["id"] for a in engine.store.get(sid)["agents"]} == expected
        # Omit agent_count to exercise the API's default group as well as the draft.
        response = await client.post(f"/api/sessions/{sid}/start", json={
            "topic": "Should our town have a curfew?", "model": "qwen3.6:latest",
        })
        assert response.status_code == 200
        await eventually(lambda: len(engine.store.messages(sid)) >= 4)
        await client.post(f"/api/sessions/{sid}/pause")
        assert {m["agent_id"] for m in engine.store.messages(sid)[:4]} == expected
        rook_prompt = next(prompt for prompt in prompts if prompt.startswith("You are Rook,"))
        assert "Devious, mischievous, and always looking for trouble" in rook_prompt
        assert "A conspiratorial midnight gathering." in rook_prompt
        assert all("Rook" in prompt for prompt in prompts[:4])
        fresh = (await client.post("/api/sessions")).json()
        assert {a["id"] for a in fresh["session"]["agents"]} == expected


async def test_new_sessions_never_receive_previous_conversation(app_factory):
    prompts = []

    async def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3.6:latest"}]})
        prompts.append(json.loads(request.content)["messages"])
        return httpx.Response(200, json={"message": {"content": "OLD_ROOM_UNIQUE_MESSAGE"}})

    async with app_factory(handler) as (app, client):
        engine = app.state.engine
        old = engine.active_id
        await start(client, old)
        await eventually(lambda: bool(engine.store.messages(old)))
        await client.post("/api/sessions")
        prompts.clear()
        await start(client, engine.active_id, topic="A completely different topic")
        await eventually(lambda: bool(prompts))
        await client.post(f"/api/sessions/{engine.active_id}/pause")
        assert "OLD_ROOM_UNIQUE_MESSAGE" not in json.dumps(prompts[0])
        assert "What makes a good city" not in json.dumps(prompts[0])


async def test_error_pauses_and_resume_retries(app_factory):
    fail = True

    async def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3.6:latest"}]})
        if fail:
            return httpx.Response(200, json={"message": {"content": "", "thinking": "hidden"}})
        return httpx.Response(200, json={"message": {"content": "Recovered."}})

    async with app_factory(handler) as (app, client):
        engine = app.state.engine
        sid = engine.active_id
        await start(client, sid)
        await eventually(lambda: engine.store.get(sid)["status"] == "paused")
        assert "empty" in engine.store.get(sid)["error"]
        assert engine.store.messages(sid) == []
        fail = False
        await client.post(f"/api/sessions/{sid}/resume")
        await eventually(lambda: bool(engine.store.messages(sid)))
        assert engine.store.get(sid)["error"] is None


async def test_cancellation_prevents_late_reply_even_if_transport_ignores_it(app_factory):
    entered, release = asyncio.Event(), asyncio.Event()

    async def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3.6:latest"}]})
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            await release.wait()
        return httpx.Response(200, json={"message": {"content": "Too late."}})

    async with app_factory(handler) as (app, client):
        engine = app.state.engine
        old = engine.active_id
        await start(client, old)
        await entered.wait()
        await client.post(f"/api/sessions/{old}/stop")
        await client.post("/api/sessions")
        release.set()
        await eventually(lambda: not engine.retired)
        assert engine.store.messages(old) == []
        assert engine.store.messages(engine.active_id) == []


async def test_validation_and_missing_models_do_not_start_loop(app_factory):
    async with app_factory() as (app, client):
        sid = app.state.engine.active_id
        for values in [{"topic": " "}, {"topic": ""}, {"topic": "x" * 2001}, {"agent_count": 1}, {"agent_count": 8}]:
            assert (await start(client, sid, **values)).status_code == 422
        assert (await start(client, sid, model="not-installed")).status_code == 503
        assert app.state.engine.store.get(sid)["status"] == "draft"
        assert (await client.get("/api/sessions/nonexistent")).status_code == 404
        assert (await client.post(f"/api/sessions/{sid}/pause")).status_code == 409
        assert (await start(client, sid, agent_count=7)).status_code == 200
        assert len(app.state.engine.store.get(sid)["agents"]) == 7
        assert (await start(client, sid)).status_code == 409


async def test_only_one_loop_starts_on_simultaneous_requests(app_factory):
    async with app_factory() as (app, client):
        sid = app.state.engine.active_id
        responses = await asyncio.gather(start(client, sid), start(client, sid))
        assert sorted(r.status_code for r in responses) == [200, 409]


async def test_shutdown_recovery_and_startup_draft(app_factory):
    async with app_factory() as (app, client):
        sid = app.state.engine.active_id
        await start(client, sid)
        await eventually(lambda: bool(app.state.engine.store.messages(sid)))
    async with app_factory() as (app, client):
        assert app.state.engine.active_id != sid
        previous = (await client.get(f"/api/sessions/{sid}")).json()
        assert previous["session"]["status"] == "interrupted"
        assert previous["session"]["ended_at"]
        assert previous["messages"]
        assert (await client.post(f"/api/sessions/{sid}/resume")).status_code == 409


def test_crash_recovery_marks_unfinished_sessions(tmp_path):
    path = tmp_path / "history.sqlite3"
    store = Store(path)
    sid = store.create("tone snapshot", None, PERSONALITIES[:3])["id"]
    store.update(sid, status="running")
    store.add_message(sid, PERSONALITIES[0], "Saved before crash.")
    store.close()
    store = Store(path)
    assert store.get(sid)["status"] == "interrupted"
    assert store.get(sid)["tone"] == "tone snapshot"
    assert len(store.messages(sid)) == 1
    store.close()


def test_context_is_bounded_and_roles_are_separate():
    session = {"topic": "Cities", "tone": "Be warm.", "agents": PERSONALITIES[:3]}
    recent = [{"agent_id": a["id"], "speaker": a["name"], "content": "x" * 1000} for a in PERSONALITIES * 12]
    for agent in PERSONALITIES[:3]:
        context = build_context(agent, session, recent)
        assert len(context) <= 32
        assert sum(len(m["content"]) for m in context) <= 20000
        assert agent["personality"] in context[0]["content"]
        assert "Be warm." in context[0]["content"]
        assert {m["role"] for m in context} == {"system", "user", "assistant"}


def test_tone_missing_empty_invalid_and_oversized(tmp_path):
    path = tmp_path / "tone.txt"
    assert load_tone(tmp_path) == ("", None)
    path.write_text("   \n", encoding="utf-8")
    assert load_tone(tmp_path) == ("", None)
    path.write_bytes(b"\xff")
    tone, warning = load_tone(tmp_path)
    assert tone == "" and "Could not read" in warning
    path.write_text("x" * 9000, encoding="utf-8")
    tone, warning = load_tone(tmp_path)
    assert len(tone) == 8000 and "8,000" in warning


@pytest.mark.parametrize("response, expected", [
    (httpx.Response(500, json={"error": "Model failed"}), "HTTP 500"),
    (httpx.Response(200, text="not json"), "invalid JSON"),
    (httpx.Response(200, json=[]), "invalid JSON"),
    (httpx.Response(200, json={"message": {"content": 4}}), "malformed"),
    (httpx.Response(200, json={"error": "out of memory"}), "out of memory"),
])
async def test_bad_ollama_replies(response, expected):
    client = Ollama("http://ollama", 1, httpx.MockTransport(lambda request: response))
    try:
        with pytest.raises(OllamaError, match=expected):
            await client.chat("qwen3.6", [])
    finally:
        await client.close()


@pytest.mark.parametrize("exception, expected", [
    (httpx.ConnectError("refused"), "Cannot reach"),
    (httpx.ReadTimeout("too slow"), "too long"),
])
async def test_ollama_transport_failures(exception, expected):
    def handler(request):
        raise exception
    client = Ollama("http://ollama", 1, httpx.MockTransport(handler))
    try:
        with pytest.raises(OllamaError, match=expected):
            await client.chat("qwen3.6", [])
    finally:
        await client.close()


async def test_models_unavailable_visible_in_api(app_factory):
    def handler(request):
        raise httpx.ConnectError("refused")
    async with app_factory(handler) as (app, client):
        response = await client.get("/api/models")
        assert response.status_code == 503
        assert "ollama serve" in response.json()["detail"]


async def test_model_list_validation_and_no_qwen_default(app_factory):
    def handler(request):
        return httpx.Response(200, json={"models": [{"name": "other:latest"}]})
    async with app_factory(handler) as (app, client):
        assert (await client.get("/api/models")).json() == {"models": ["other:latest"], "preferred": None}


async def test_default_qwen_tag_is_preferred_over_other_variants(app_factory):
    def handler(request):
        return httpx.Response(200, json={"models": [{"name": "qwen3.6:27b"}, {"name": "qwen3.6:latest"}]})
    async with app_factory(handler) as (app, client):
        assert (await client.get("/api/models")).json()["preferred"] == "qwen3.6:latest"


async def test_event_stream_snapshot_updates_and_reconnection(app_factory):
    # Consume the actual StreamingResponse iterator without buffering an endless ASGI request.
    class Request:
        async def is_disconnected(self):
            return False

    async with app_factory() as (app, client):
        engine = app.state.engine
        sid = engine.active_id
        route = next(route for route in app.routes if getattr(route, "path", "") == "/api/sessions/{sid}/events")
        response = await route.endpoint(sid, Request())
        stream = response.body_iterator
        first = await anext(stream)
        assert first.startswith("event: snapshot")
        assert json.loads(first.split("data: ")[1])["messages"] == []
        engine.store.add_message(sid, PERSONALITIES[0], "First message")
        await engine.notify()
        update = await anext(stream)
        assert update.startswith("event: update")
        assert len(json.loads(update.split("data: ")[1])["messages"]) == 1
        await stream.aclose()
        response = await route.endpoint(sid, Request())
        reconnected = response.body_iterator
        snapshot = json.loads((await anext(reconnected)).split("data: ")[1])
        assert snapshot["messages"][0]["content"] == "First message"
        await reconnected.aclose()
