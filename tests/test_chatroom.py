import asyncio
import json

import httpx
import pytest

from chatroom.agents import DEFAULT_AGENT_IDS, PERSONALITIES, build_context
from chatroom.ollama import Ollama, OllamaError
from chatroom.store import Store


async def eventually(predicate, timeout=2):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


async def start(client, sid, **overrides):
    payload = {"topic": "What makes a good city?", "model": "qwen3.6:latest",
               "agent_ids": ["explorer", "skeptic", "pragmatist"]}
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


async def test_submitted_tone_is_saved_fixed_and_agent_prompts_are_distinct(app_factory):
    prompts = []

    async def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3.6:latest"}]})
        prompts.append(json.loads(request.content)["messages"])
        return httpx.Response(200, json={"message": {"content": "Ahoy!"}})

    async with app_factory(handler) as (app, client):
        engine = app.state.engine
        sid = engine.active_id
        response = await start(client, sid, tone="  Speak like friendly pirates.\n")
        assert response.json()["session"]["tone"] == "Speak like friendly pirates."
        assert response.json()["session"]["tone_loaded"] is True
        await eventually(lambda: len(prompts) >= 3)
        await client.post(f"/api/sessions/{sid}/pause")
        assert (await start(client, sid, tone="Now be formal.")).status_code == 409
        before = len(prompts)
        await client.post(f"/api/sessions/{sid}/resume")
        await eventually(lambda: len(prompts) > before)
        await client.post(f"/api/sessions/{sid}/pause")
        assert len({prompt[0]["content"] for prompt in prompts[:3]}) == 3
        assert all("friendly pirates" in prompt[0]["content"] and "Now be formal" not in prompt[0]["content"] for prompt in prompts)
        assert any("Ahoy!" in message["content"] for message in prompts[1][1:])
        saved = (await client.get(f"/api/sessions/{sid}")).json()["session"]
        assert saved["tone"] == "Speak like friendly pirates."
        fresh = (await client.post("/api/sessions")).json()
        assert fresh["session"]["tone"] == ""
        assert fresh["session"]["tone_loaded"] is False


async def test_default_room_includes_troublemaker_with_tone_and_a_fair_turn(app_factory):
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
        config = (await client.get("/api/config")).json()
        assert set(config["default_agent_ids"]) == expected
        assert {agent["id"] for agent in config["agents"]} == {agent["id"] for agent in PERSONALITIES}
        response = await client.post(f"/api/sessions/{sid}/start", json={
            "topic": "Should our town have a curfew?", "model": "qwen3.6:latest",
            "tone": "A conspiratorial midnight gathering.",
            "agent_ids": config["default_agent_ids"],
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
        await start(client, old, tone="OLD_ROOM_UNIQUE_TONE")
        await eventually(lambda: bool(engine.store.messages(old)))
        await client.post("/api/sessions")
        prompts.clear()
        await start(client, engine.active_id, topic="A completely different topic", tone="NEW_ROOM_UNIQUE_TONE")
        await eventually(lambda: bool(prompts))
        await client.post(f"/api/sessions/{engine.active_id}/pause")
        assert "OLD_ROOM_UNIQUE_MESSAGE" not in json.dumps(prompts[0])
        assert "What makes a good city" not in json.dumps(prompts[0])
        assert "OLD_ROOM_UNIQUE_TONE" not in json.dumps(prompts[0])
        assert "NEW_ROOM_UNIQUE_TONE" in prompts[0][0]["content"]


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
        for values in [{"topic": " "}, {"topic": ""}, {"topic": "x" * 2001}]:
            assert (await start(client, sid, **values)).status_code == 422
        assert (await start(client, sid, model="not-installed")).status_code == 503
        assert (await start(client, sid, model="not-installed", tone="Must not be saved on failure")).status_code == 503
        assert app.state.engine.store.get(sid)["status"] == "draft"
        assert app.state.engine.store.get(sid)["tone"] == ""
        assert (await client.get("/api/sessions/nonexistent")).status_code == 404
        assert (await client.post(f"/api/sessions/{sid}/pause")).status_code == 409
        assert (await start(client, sid, agent_ids=[a["id"] for a in PERSONALITIES])).status_code == 200
        assert len(app.state.engine.store.get(sid)["agents"]) == 7
        assert (await start(client, sid)).status_code == 409


@pytest.mark.parametrize("agent_ids", [
    [], ["troublemaker"], ["troublemaker", "unknown"], ["troublemaker", "troublemaker"],
    ["explorer", "skeptic", "pragmatist", "troublemaker", "creative", "empath", "analyst", "explorer"],
    None, "troublemaker,analyst", ["troublemaker", 4],
])
async def test_invalid_agent_selections_are_rejected_before_ollama(app_factory, agent_ids):
    requests = []

    def handler(request):
        requests.append(request)
        raise AssertionError("Invalid selections must not reach Ollama")

    async with app_factory(handler) as (app, client):
        engine = app.state.engine
        sid = engine.active_id
        response = await start(client, sid, agent_ids=agent_ids)
        assert response.status_code == 422
        assert requests == []
        assert engine.store.get(sid)["status"] == "draft"
        assert [a["id"] for a in engine.store.get(sid)["agents"]] == list(DEFAULT_AGENT_IDS)
        assert engine.task is None


async def test_explicit_agent_selection_is_required(app_factory):
    async with app_factory() as (app, client):
        sid = app.state.engine.active_id
        payload = {"topic": "A topic", "model": "qwen3.6:latest"}
        assert (await client.post(f"/api/sessions/{sid}/start", json=payload)).status_code == 422
        # The retired count field cannot silently pick a group for an old client.
        assert (await client.post(f"/api/sessions/{sid}/start", json=payload | {"agent_count": 2})).status_code == 422


async def test_selected_pair_controls_speakers_prompts_and_saved_membership(app_factory):
    prompts = []

    async def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3.6:latest"}]})
        prompts.append(json.loads(request.content)["messages"][0]["content"])
        return httpx.Response(200, json={"message": {"content": "A contribution from this pair."}})

    async with app_factory(handler) as (app, client):
        engine = app.state.engine
        sid = engine.active_id
        # Reversed request order still uses catalog order in the saved roster.
        response = await start(client, sid, agent_ids=["analyst", "troublemaker"], tone="A lively debate.")
        assert response.status_code == 200
        assert [a["id"] for a in response.json()["session"]["agents"]] == ["troublemaker", "analyst"]
        await eventually(lambda: len(engine.store.messages(sid)) >= 4)
        await client.post(f"/api/sessions/{sid}/pause")
        messages = engine.store.messages(sid)
        assert {m["agent_id"] for m in messages} == {"troublemaker", "analyst"}
        assert all(a["agent_id"] != b["agent_id"] for a, b in zip(messages, messages[1:]))
        assert all(prompt.startswith(("You are Rook,", "You are Ada,")) for prompt in prompts)
        for prompt in prompts:
            expected_peer = "Ada" if prompt.startswith("You are Rook,") else "Rook"
            assert f"Other participants: {expected_peer}\n" in prompt
            assert "A lively debate." in prompt
        assert (await start(client, sid, agent_ids=["explorer", "skeptic"])).status_code == 409
        await client.post(f"/api/sessions/{sid}/resume")
        await eventually(lambda: len(engine.store.messages(sid)) > len(messages))
        await client.post(f"/api/sessions/{sid}/stop")
    async with app_factory() as (app, client):
        session = (await client.get(f"/api/sessions/{sid}")).json()["session"]
        assert [a["id"] for a in session["agents"]] == ["troublemaker", "analyst"]
        assert session["tone"] == "A lively debate."
        assert [a["id"] for a in app.state.engine.store.get(app.state.engine.active_id)["agents"]] == list(DEFAULT_AGENT_IDS)


async def test_only_one_loop_starts_on_simultaneous_requests(app_factory):
    async with app_factory() as (app, client):
        sid = app.state.engine.active_id
        responses = await asyncio.gather(start(client, sid), start(client, sid))
        assert sorted(r.status_code for r in responses) == [200, 409]


async def test_shutdown_recovery_and_startup_draft(app_factory):
    async with app_factory() as (app, client):
        sid = app.state.engine.active_id
        await start(client, sid, tone="Reflective and warm.")
        await eventually(lambda: bool(app.state.engine.store.messages(sid)))
    async with app_factory() as (app, client):
        assert app.state.engine.active_id != sid
        previous = (await client.get(f"/api/sessions/{sid}")).json()
        assert previous["session"]["status"] == "interrupted"
        assert previous["session"]["ended_at"]
        assert previous["session"]["tone"] == "Reflective and warm."
        assert previous["session"]["tone_loaded"] is True
        assert previous["messages"]
        assert app.state.engine.store.get(app.state.engine.active_id)["tone"] == ""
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


@pytest.mark.parametrize("tone", [None, "", " \n\t "])
async def test_blank_or_omitted_tone_uses_default_personalities(app_factory, tone):
    async with app_factory() as (app, client):
        engine = app.state.engine
        kwargs = {} if tone is None else {"tone": tone}
        response = await start(client, engine.active_id, **kwargs)
        assert response.status_code == 200
        session = response.json()["session"]
        assert session["tone"] == ""
        assert session["tone_loaded"] is False
        assert "<tone>" not in build_context(session["agents"][0], session, [])[0]["content"]


async def test_tone_length_validation(app_factory):
    async with app_factory() as (app, client):
        engine = app.state.engine
        sid = engine.active_id
        response = await start(client, sid, tone="x" * 8001)
        assert response.status_code == 422
        assert engine.store.get(sid)["status"] == "draft"
        assert engine.store.get(sid)["tone"] == ""
        assert (await start(client, sid, tone="x" * 8000)).status_code == 200
        assert engine.store.get(sid)["tone"] == "x" * 8000


@pytest.mark.parametrize("contents", [b"Be formal.", b"\xff", b"x" * 9000])
async def test_tone_file_is_ignored_and_untouched(app_factory, tmp_path, contents):
    path = tmp_path / "tone.txt"
    path.write_bytes(contents)
    async with app_factory() as (app, client):
        engine = app.state.engine
        config = (await client.get("/api/config")).json()
        assert "tone_loaded" not in config and "tone_warning" not in config
        assert engine.store.get(engine.active_id)["tone"] == ""
        assert (await start(client, engine.active_id)).json()["session"]["tone"] == ""
        assert path.read_bytes() == contents


async def test_legacy_history_tone_and_warning_column_are_preserved(app_factory, tmp_path):
    store = Store(tmp_path / "data" / "chatroom.sqlite3")
    sid = store.create("A legacy tone snapshot.", "Old file warning", PERSONALITIES[:3])["id"]
    store.update(sid, status="stopped")
    store.close()
    async with app_factory() as (app, client):
        session = (await client.get(f"/api/sessions/{sid}")).json()["session"]
        assert session["tone"] == "A legacy tone snapshot."
        assert session["tone_loaded"] is True
        assert "tone_warning" not in session
        assert app.state.engine.store.get(sid)["tone_warning"] == "Old file warning"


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
        assert json.loads(first.split("data: ")[1])["session"]["tone"] == ""
        engine.store.add_message(sid, PERSONALITIES[0], "First message")
        await engine.notify()
        update = await anext(stream)
        assert update.startswith("event: update")
        assert len(json.loads(update.split("data: ")[1])["messages"]) == 1
        await start(client, sid, tone="Reflective and warm.")
        await client.post(f"/api/sessions/{sid}/pause")
        tone_update = json.loads((await anext(stream)).split("data: ")[1])
        assert tone_update["session"]["tone"] == "Reflective and warm."
        await stream.aclose()
        response = await route.endpoint(sid, Request())
        reconnected = response.body_iterator
        snapshot = json.loads((await anext(reconnected)).split("data: ")[1])
        assert snapshot["messages"][0]["content"] == "First message"
        assert snapshot["session"]["tone"] == "Reflective and warm."
        await reconnected.aclose()
