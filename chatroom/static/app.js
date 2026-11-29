"use strict";

const $ = (id) => document.getElementById(id);
const state = { session: null, activeId: null, draftId: null, messages: new Map(), source: null, viewVersion: 0, modelsReady: false, busy: false, nearBottom: true, catalog: [], defaultAgentIds: [], selectedAgentIds: new Set() };

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function api(path, options = {}) {
  const response = await fetch(path, { ...options, headers: { "Content-Type": "application/json", ...options.headers } });
  const data = await response.json();
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail : "Please check the topic, tone, model, and selected agents.";
    throw new Error(detail);
  }
  return data;
}

function notice(message) {
  $("notice").textContent = message || "";
  $("notice").hidden = !message;
}

function renderRoster(agents, speaking = null) {
  $("roster").replaceChildren(...agents.map((agent) => {
    const row = element("div", `agent${speaking === agent.id ? " is-speaking" : ""}`);
    row.style.setProperty("--agent-color", agent.color);
    const details = element("div");
    details.append(element("div", "agent-name", agent.name), element("div", "agent-role", agent.role));
    row.append(element("div", "avatar", agent.name[0]), details);
    return row;
  }));
  $("agent-total").textContent = agents.length;
}

function selectedAgents() {
  return state.catalog.filter((agent) => state.selectedAgentIds.has(agent.id));
}

function renderAgentPicker() {
  $("agent-choices").replaceChildren(...state.catalog.map((agent) => {
    const label = element("label", "agent-choice");
    label.style.setProperty("--agent-color", agent.color);
    const checkbox = element("input");
    checkbox.type = "checkbox";
    checkbox.name = "agent_ids";
    checkbox.value = agent.id;
    checkbox.id = `agent-${agent.id}`;
    const avatar = element("span", "avatar", agent.name[0]);
    avatar.setAttribute("aria-hidden", "true");
    const details = element("span", "agent-details");
    details.append(element("span", "agent-name", agent.name), element("span", "agent-role", agent.role));
    label.append(checkbox, avatar, details);
    return label;
  }));
}

function renderMetadata() {
  const s = state.session;
  if (!s) return;
  const current = s.id === state.activeId;
  const draft = s.status === "draft" && current;
  $("session-id").textContent = s.id.slice(0, 8).toUpperCase();
  $("session-date").textContent = new Date(s.created_at).toLocaleDateString(undefined, { month: "long", day: "numeric", year: "numeric" }).toUpperCase();
  $("room-title").textContent = s.topic || "A few minds. A different perspective.";
  $("room-title").classList.toggle("live-title", !draft);
  $("room-subtitle").textContent = draft ? "Give them something to think about. See where it goes." : `${s.agents.length} distinct perspectives${s.model ? ` · ${s.model}` : ""}`;
  $("status").textContent = draft ? "Ready to begin" : s.status;
  $("status").dataset.status = s.status;
  $("setup").hidden = !draft;
  $("conversation").hidden = draft;
  $("session-footnote").hidden = draft;
  $("pause").hidden = !current || s.status !== "running";
  $("resume").hidden = !current || s.status !== "paused";
  $("stop").hidden = !current || !["running", "paused"].includes(s.status);
  $("current-room").hidden = current;
  $("tone-badge").textContent = $("tone").value.trim() ? "Custom tone" : "Default personalities";
  $("session-tone").hidden = draft;
  $("tone-summary").textContent = s.tone_loaded ? "Custom tone" : "Default personalities";
  $("applied-tone").textContent = s.tone || "No custom tone. Agents use their default personalities.";
  const speaker = s.agents.find((a) => a.id === s.speaking);
  $("speaking").hidden = !speaker || s.status !== "running";
  $("speaking-text").textContent = speaker ? `${speaker.name} is considering a reply…` : "";
  $("empty-state").hidden = draft || state.messages.size > 0 || Boolean(speaker);
  $("empty-state").textContent = s.status === "running" ? "The room is ready. The first thought is on its way." : "No contributions were made in this session.";
  $("message-count").textContent = `${state.messages.size} contribution${state.messages.size === 1 ? "" : "s"}`;
  renderRoster(draft ? selectedAgents() : s.agents, s.speaking);
  updateButtons();
}

function updateButtons() {
  for (const id of ["new-session", "pause", "resume", "stop"]) $(id).disabled = state.busy;
  const count = state.selectedAgentIds.size;
  $("start").disabled = state.busy || !state.modelsReady || count < 2;
  $("agent-selection").disabled = state.busy;
  $("selection-count").textContent = `${count} selected`;
  $("agent-help").textContent = count < 2 ? "Choose at least two agents to start." : "Check the personalities you want in this conversation.";
  $("agent-help").classList.toggle("selection-error", count < 2);
  for (const checkbox of $("agent-choices").querySelectorAll("input")) {
    checkbox.checked = state.selectedAgentIds.has(checkbox.value);
    checkbox.closest("label").classList.toggle("is-selected", checkbox.checked);
  }
}

function messageNode(message) {
  const agent = state.session.agents.find((a) => a.id === message.agent_id) || { color: "#b9e879", role: "Participant" };
  const article = element("article", "message");
  article.dataset.messageId = message.id;
  article.style.setProperty("--agent-color", agent.color);
  const header = element("div", "message-header");
  const time = element("time", "", new Date(message.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
  time.dateTime = message.created_at;
  time.title = new Date(message.created_at).toLocaleString();
  header.append(element("span", "message-name", message.speaker), element("span", "message-role", agent.role), time);
  article.append(element("div", "avatar", message.speaker[0]), header, element("p", "", message.content));
  return article;
}

function applySnapshot(data, reset = false) {
  const previousStatus = state.session?.status;
  const previousActive = state.activeId;
  const wasNearBottom = state.nearBottom;
  state.activeId = data.active_id;
  state.session = data.session;
  if (reset) {
    state.messages.clear();
    $("conversation").replaceChildren();
  }
  let added = false;
  for (const message of data.messages) {
    if (state.messages.has(message.id)) continue;
    state.messages.set(message.id, message);
    $("conversation").append(messageNode(message));
    added = true;
  }
  renderMetadata();
  if (data.session.error) notice(data.session.error);
  if (previousStatus !== data.session.status || previousActive !== state.activeId) refreshHistory().catch((error) => notice(error.message));
  if (added && wasNearBottom && !reset) {
    window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "instant" });
  } else if (added && !wasNearBottom) {
    $("jump-latest").hidden = false;
  }
}

function subscribe(sid, version) {
  state.source?.close();
  const source = new EventSource(`/api/sessions/${sid}/events`);
  state.source = source;
  for (const eventName of ["snapshot", "update"]) {
    source.addEventListener(eventName, (event) => {
      if (version !== state.viewVersion) return;
      applySnapshot(JSON.parse(event.data));
    });
  }
  source.onopen = () => {
    if (version !== state.viewVersion) return;
    $("connection").textContent = "Live connection";
    $("connection").classList.add("connected");
  };
  source.onerror = () => {
    if (version !== state.viewVersion) return;
    $("connection").textContent = "Reconnecting…";
    $("connection").classList.remove("connected");
  };
}

async function openSession(sid) {
  const version = ++state.viewVersion;
  state.source?.close();
  const data = await api(`/api/sessions/${sid}`);
  if (version !== state.viewVersion) return;
  notice("");
  if (data.session.status === "draft" && state.draftId !== sid) {
    state.draftId = sid;
    $("topic").value = "";
    $("tone").value = "";
    state.selectedAgentIds = new Set(state.defaultAgentIds);
  }
  $("session-tone").open = false;
  state.nearBottom = true;
  $("jump-latest").hidden = true;
  applySnapshot(data, true);
  window.scrollTo({ top: 0, behavior: "instant" });
  subscribe(sid, version);
  await refreshHistory();
}

async function refreshHistory() {
  const data = await api("/api/sessions");
  const viewId = state.session?.id;
  state.activeId = data.active_id;
  $("history").replaceChildren(...data.sessions.map((session) => {
    const button = element("button", `history-item${viewId === session.id ? " selected" : ""}`);
    button.type = "button";
    button.setAttribute("aria-current", viewId === session.id ? "page" : "false");
    const date = new Date(session.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric" });
    button.append(element("span", "history-title", session.topic || "A new conversation"), element("small", "", `${date} · ${session.status} · ${session.id.slice(0, 4)}`));
    button.addEventListener("click", () => openSession(session.id).catch((error) => notice(error.message)));
    return button;
  }));
  renderMetadata();
}

async function loadModels() {
  $("refresh-models").disabled = true;
  state.modelsReady = false;
  updateButtons();
  try {
    const data = await api("/api/models");
    const previous = $("model").value;
    const placeholder = element("option", "", data.models.length ? "Choose an installed model" : "No installed models found");
    placeholder.value = "";
    const options = data.models.map((name) => { const option = element("option", "", name); option.value = name; return option; });
    $("model").replaceChildren(placeholder, ...options);
    $("model").value = data.models.includes(previous) ? previous : (data.preferred || "");
    $("model").disabled = data.models.length === 0;
    $("model-error").textContent = data.models.length ? "" : "Install your model with Ollama, then refresh this list.";
    $("model-error").hidden = data.models.length > 0;
    state.modelsReady = Boolean($("model").value);
  } catch (error) {
    const option = element("option", "", "Ollama unavailable");
    option.value = "";
    $("model").replaceChildren(option);
    $("model").disabled = true;
    $("model-error").textContent = error.message;
    $("model-error").hidden = false;
  } finally {
    $("refresh-models").disabled = false;
    updateButtons();
  }
}

async function perform(action) {
  if (state.busy) return;
  state.busy = true;
  notice("");
  updateButtons();
  try { await action(); }
  catch (error) { notice(error.message); }
  finally { state.busy = false; updateButtons(); }
}

$("new-session").addEventListener("click", () => perform(async () => {
  const data = await api("/api/sessions", { method: "POST" });
  await openSession(data.session.id);
}));
$("start-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (state.selectedAgentIds.size < 2) return;
  perform(async () => {
    const sid = state.session.id;
    const data = await api(`/api/sessions/${sid}/start`, { method: "POST", body: JSON.stringify({ topic: $("topic").value, tone: $("tone").value, model: $("model").value, agent_ids: selectedAgents().map((agent) => agent.id) }) });
    if (state.session.id === sid) applySnapshot(data);
  });
});
for (const action of ["pause", "resume", "stop"]) {
  $(action).addEventListener("click", () => perform(async () => {
    const sid = state.session.id;
    const data = await api(`/api/sessions/${sid}/${action}`, { method: "POST" });
    if (state.session.id === sid) applySnapshot(data);
  }));
}
$("agent-choices").addEventListener("change", (event) => {
  if (event.target.type !== "checkbox") return;
  if (event.target.checked) state.selectedAgentIds.add(event.target.value);
  else state.selectedAgentIds.delete(event.target.value);
  renderMetadata();
});
$("tone").addEventListener("input", () => {
  $("tone-badge").textContent = $("tone").value.trim() ? "Custom tone" : "Default personalities";
});
$("model").addEventListener("change", () => { state.modelsReady = Boolean($("model").value); updateButtons(); });
$("refresh-models").addEventListener("click", loadModels);
$("refresh-history").addEventListener("click", () => refreshHistory().catch((error) => notice(error.message)));
$("current-room").addEventListener("click", () => openSession(state.activeId).catch((error) => notice(error.message)));
$("jump-latest").addEventListener("click", () => { window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "instant" }); $("jump-latest").hidden = true; });
window.addEventListener("scroll", () => {
  state.nearBottom = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 160;
  if (state.nearBottom) $("jump-latest").hidden = true;
}, { passive: true });

async function init() {
  try {
    const config = await api("/api/config");
    state.activeId = config.active_id;
    state.catalog = config.agents;
    state.defaultAgentIds = config.default_agent_ids;
    state.selectedAgentIds = new Set(state.defaultAgentIds);
    renderAgentPicker();
    await openSession(config.active_id);
    await loadModels();
  } catch (error) {
    notice(`Could not open the room. ${error.message} Refresh this page to try again.`);
    $("connection").textContent = "Disconnected";
  }
}
init();
