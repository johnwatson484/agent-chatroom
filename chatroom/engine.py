import asyncio
import logging
import random

from .agents import DEFAULT_AGENT_IDS, build_context, select_agents
from .config import Config
from .ollama import Ollama, OllamaError
from .store import Store, now


class SessionConflict(Exception):
    pass


class Engine:
    def __init__(self, config: Config, store: Store, ollama: Ollama):
        self.config, self.store, self.ollama = config, store, ollama
        self.active_id = store.create("", None, select_agents(DEFAULT_AGENT_IDS))["id"]
        self.lock = asyncio.Lock()
        self.changed = asyncio.Condition()
        self.revision = 0
        self.epoch = 0
        self.task: asyncio.Task | None = None
        self.retired: set[asyncio.Task] = set()
        self.turns: list[dict] = []
        self.last_speaker: str | None = None
        self.speaking: str | None = None

    async def notify(self):
        async with self.changed:
            self.revision += 1
            self.changed.notify_all()

    def snapshot(self, sid: str, after: int = 0) -> dict:
        session = self.store.get(sid)
        session["tone_loaded"] = bool(session["tone"])
        # Retain the legacy database column without exposing file-loading warnings.
        session.pop("tone_warning", None)
        session["speaking"] = self.speaking if sid == self.active_id else None
        return {"session": session, "messages": self.store.messages(sid, after), "active_id": self.active_id}

    def require_active(self, sid: str, states: set[str]) -> dict:
        session = self.store.get(sid)
        if sid != self.active_id or session["status"] not in states:
            raise SessionConflict("This session cannot perform that action. Open the current room or start a new session.")
        return session

    def cancel(self):
        self.epoch += 1
        self.speaking = None
        if self.task:
            old = self.task
            old.cancel()
            self.retired.add(old)
            old.add_done_callback(self.retired.discard)
            self.task = None

    def launch(self):
        self.epoch += 1
        self.task = asyncio.create_task(self.run(self.active_id, self.epoch))

    async def new_session(self) -> dict:
        async with self.lock:
            self.cancel()
            previous = self.store.get(self.active_id)
            if previous["status"] in {"draft", "running", "paused"}:
                self.store.update(self.active_id, status="stopped", ended_at=now(), error=None)
            session = self.store.create("", None, select_agents(DEFAULT_AGENT_IDS))
            self.active_id = session["id"]
            self.turns, self.last_speaker = [], None
            await self.notify()
            return self.snapshot(self.active_id)

    async def start(self, sid: str, topic: str, model: str, agent_ids: list[str], tone: str = ""):
        agents = select_agents(agent_ids)
        # Discovery is read-only; re-check state after it completes.
        async with self.lock:
            self.require_active(sid, {"draft"})
        if model not in await self.ollama.models():
            raise OllamaError("The selected model is not installed. Refresh the model list and choose an installed model.")
        async with self.lock:
            self.require_active(sid, {"draft"})
            self.store.update(sid, topic=topic, tone=tone, model=model, agents=agents, status="running", error=None)
            self.launch()
            await self.notify()

    async def control(self, sid: str, action: str):
        async with self.lock:
            states = {"pause": {"running"}, "resume": {"paused"}, "stop": {"draft", "running", "paused"}}
            self.require_active(sid, states[action])
            if action == "resume":
                self.store.update(sid, status="running", error=None)
                self.launch()
            else:
                self.cancel()
                self.store.update(sid, status="paused" if action == "pause" else "stopped", error=None,
                                  ended_at=now() if action == "stop" else None)
            await self.notify()

    def next_agent(self, agents: list[dict]) -> dict:
        if not self.turns:
            self.turns = list(agents)
            random.shuffle(self.turns)
            if self.turns[0]["id"] == self.last_speaker:
                self.turns[0], self.turns[1] = self.turns[1], self.turns[0]
        return self.turns[0]

    async def run(self, sid: str, epoch: int):
        try:
            while True:
                async with self.lock:
                    if epoch != self.epoch:
                        return
                    session = self.require_active(sid, {"running"})
                    agent = self.next_agent(session["agents"])
                    self.speaking = agent["id"]
                    context = build_context(agent, session, self.store.recent(sid))
                    await self.notify()
                reply = await self.ollama.chat(session["model"], context)
                async with self.lock:
                    if epoch != self.epoch:
                        return
                    self.store.add_message(sid, agent, reply)
                    self.turns.pop(0)
                    self.last_speaker, self.speaking = agent["id"], None
                    await self.notify()
                await asyncio.sleep(self.config.turn_delay)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not isinstance(exc, OllamaError):
                logging.exception("Agent loop failed")
            async with self.lock:
                if epoch == self.epoch:
                    self.speaking = None
                    self.store.update(sid, status="paused", error=str(exc) if isinstance(exc, OllamaError)
                                      else "The conversation encountered an error. Check the server log and resume.")
                    await self.notify()

    async def shutdown(self):
        async with self.lock:
            self.cancel()
            session = self.store.get(self.active_id)
            if session["status"] in {"draft", "running", "paused"}:
                self.store.update(self.active_id, status="interrupted", ended_at=now())
            await self.notify()
        if self.retired:
            await asyncio.gather(*list(self.retired), return_exceptions=True)
