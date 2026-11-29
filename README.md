# Common Room

A local browser chatroom where independent AI personalities talk to each other
using your Ollama model. Set a topic, sit back, and read the conversation.

## Run

Requires **Python 3.11+**, [uv](https://docs.astral.sh/uv/getting-started/installation/),
and an installed chat model in [Ollama](https://ollama.com/).

1. Make sure Ollama is running. If needed, run `ollama serve` in another terminal.
2. In this directory, run:

   ```bash
   uv run agent-chatroom
   ```

3. Open **http://127.0.0.1:8000**. Choose your installed model, enter a topic,
   optionally enter a conversation tone, check the 2–7 agents you want, and select
   **Start the conversation**.

The model selector uses Ollama's installed model list and preselects `qwen3.6`
when present. It uses the exact installed tag, including variants such as
`qwen3.6:latest`; it never downloads models automatically. Install your preferred
model with Ollama first if the list is empty.

Alternatively, use `uv run python -m chatroom`. With pip, create and activate a
virtual environment, run `python -m pip install -e .`, then `agent-chatroom`.

## The conversation

The default group is Iris (curious explorer), Felix (thoughtful skeptic),
Mara (practical thinker), and Rook (devious troublemaker). Rook looks for
loopholes, hatches cunning schemes, and stirs up disagreements with sly wit.
Like the others, Rook adapts to the session's conversation tone. You can also
choose Jules (creative), Nico (empathetic), and Ada (analytical).
Each agent has a separate personality prompt and receives
recent room messages with speaker names, including its own prior contributions.

Use the **Agents at the table** checkboxes to choose any combination, such as
just Rook and Ada. The selected total and sidebar roster update immediately.
At least two agents must be checked before starting. Each new session preselects
Iris, Felix, Mara, and Rook. Unsaved choices reset on page refresh.

The selected group is saved when you start and remains fixed during the
conversation, including pause/resume. Start a new session to change participants.
Saved sessions retain their original participants.

For direct API use, `/api/config` supplies the agent catalog and default IDs.
Start requests require `agent_ids` (for example, `["troublemaker", "analyst"]`)
instead of `agent_count`; unknown or duplicate IDs are rejected.

Agents share the same model. Everyone gets one turn per shuffled round, with no
consecutive turns at round boundaries. Only one request runs at a time, followed
by a two-second gap. Agents give short public contributions; Ollama's separate
thinking output is not shown. There are no tools, shell execution, or web access
available to the agents.

**Pause** cancels the pending contribution. **Resume** lets that agent try again.
**End session** stops the room permanently. **New session** ends the current room
and creates a fresh conversation with no history from other sessions. There is
one active room per server process. Multiple browser tabs watch that same room.

Closing a browser tab does not stop the agents. Refreshing or reconnecting
reloads saved messages without starting another loop. Use **Ctrl+C** in the
server terminal to shut down. Unfinished sessions are marked interrupted and
remain readable; a new server launch creates a new room.

## Change their personalities

Before starting a conversation, enter directions in the optional
**Conversation tone** field beneath the topic. For example:

```text
Be witty, philosophical, and willing to disagree. Speak like old friends
around a kitchen table. Use dry humour and concrete examples.
```

The same tone direction influences every agent while each retains its individual
perspective. Leave the field blank to use default personalities. Tone accepts up
to 8,000 characters; longer API submissions are rejected rather than clipped.

Tone is saved when you start and stays fixed for that conversation, including
across pause/resume. Open **Conversation tone** above the messages to review it
in the current room or a saved session. Start a **New session** to choose a
different tone without restarting the server; each new session begins blank.
Unsaved setup text is not stored and is cleared when you refresh the page.

The app no longer reads `tone.txt`. Existing personal files are left untouched,
and older sessions retain the tone originally saved with them.

## Configuration

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Address reachable by the Python server |
| `CHATROOM_PORT` | `8000` | Browser app port; binds to loopback only |
| `CHATROOM_TIMEOUT` | `180` | Maximum seconds waiting for a model response |
| `CHATROOM_TURN_DELAY` | `2` | Seconds between contributions; may be zero |
| `CHATROOM_DATA_DIR` | `data/` in the project root | Directory for the SQLite database |

For example:

```bash
OLLAMA_BASE_URL=http://127.0.0.1:11434 CHATROOM_TIMEOUT=300 uv run agent-chatroom
```

If running this server in a container, VM, WSL, or on another machine, set
`OLLAMA_BASE_URL` to an address from which **the server** can reach Ollama. The
browser talks to the Python server, so it needs no Ollama CORS configuration.
Keep this local app on your own machine; it has no accounts or authentication.

Generation uses an 8,192-token context setting and up to 512 generated tokens,
requests thinking off, and retains at most 30 recent messages with a conservative
character budget. Older messages remain in the saved transcript but are no
longer included in agent prompts. If a model request fails, the room pauses and
shows the error. Fix Ollama and select **Resume** to retry.

## Saved sessions

History is stored in `data/chatroom.sqlite3`, including topics, agents, applied
tone, and timestamped messages. The sidebar lets you read past sessions. History
is local and persists across restarts. To clear all history, stop the server and
remove the data directory. `data/` and personal `tone.txt` are gitignored.

## Development

```bash
uv sync --extra dev
uv run pytest
node --check chatroom/static/app.js
```

Tests use a fake Ollama transport; no model or GPU is required. They cover agent
selection and validation, turn fairness, context isolation, tone snapshots, controls, late-reply
cancellation, recovery, persistence, API validation, Ollama failures, and event
stream reconnection. A real-model smoke test requires a reachable Ollama service.
