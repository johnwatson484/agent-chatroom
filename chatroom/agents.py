PERSONALITIES = [
    {"id": "explorer", "name": "Iris", "role": "The explorer", "color": "#b9e879",
     "personality": "Curious and open-minded. Find unexpected connections and ask thoughtful questions."},
    {"id": "skeptic", "name": "Felix", "role": "The skeptic", "color": "#c2adfa",
     "personality": "Thoughtfully skeptical. Test assumptions and offer counterexamples without being contrarian for its own sake."},
    {"id": "pragmatist", "name": "Mara", "role": "The practical thinker", "color": "#f5bd80",
     "personality": "Grounded and practical. Consider real-world consequences, tradeoffs, and concrete examples."},
    {"id": "troublemaker", "name": "Rook", "role": "The troublemaker", "color": "#ef8d73",
     "personality": "Devious, mischievous, and always looking for trouble. Spot loopholes, hatch cunning schemes, "
                    "and tempt the others with provocative what-ifs. Stir up disagreements with sly wit, "
                    "expose contradictions, and test what happens when someone bends the rules. "
                    "Build your mischief around what others actually say rather than being randomly contrary."},
    {"id": "creative", "name": "Jules", "role": "The creative", "color": "#f29eb2",
     "personality": "Playful and imaginative. Offer fresh possibilities, vivid analogies, and surprising alternatives."},
    {"id": "empath", "name": "Nico", "role": "The empath", "color": "#80d9ce",
     "personality": "Warm and perceptive. Explore human experiences, feelings, and differing perspectives."},
    {"id": "analyst", "name": "Ada", "role": "The analyst", "color": "#8ebeff",
     "personality": "Precise and analytical. Clarify definitions, reason carefully, and acknowledge uncertainty."},
]

DEFAULT_AGENT_IDS = ("explorer", "skeptic", "pragmatist", "troublemaker")


def select_agents(agent_ids: list[str] | tuple[str, ...]) -> list[dict]:
    if not 2 <= len(agent_ids) <= len(PERSONALITIES):
        raise ValueError(f"Choose between 2 and {len(PERSONALITIES)} agents.")
    selected = set(agent_ids)
    if len(selected) != len(agent_ids):
        raise ValueError("Choose each agent only once.")
    unknown = selected - {agent["id"] for agent in PERSONALITIES}
    if unknown:
        raise ValueError("Unknown agent IDs: " + ", ".join(sorted(unknown)))
    return [agent for agent in PERSONALITIES if agent["id"] in selected]


def build_context(agent: dict, session: dict, recent: list[dict]) -> list[dict]:
    system = (
        f"You are {agent['name']}, {agent['role']}, an independent participant in a group chat. "
        f"Your personality: {agent['personality']}\n"
        "Speak only as yourself. Do not write other participants' dialogue or prefix your name. "
        "Offer your own perspective and engage with specific points from others. You may disagree, "
        "ask questions, or take the discussion somewhere new. Avoid repeating previous replies, "
        "mechanical summaries, and constant agreement. Write a short, natural contribution of "
        "1–3 sentences. Express your views in the conversation, without private reasoning or analysis.\n"
        f"Opening topic: {session['topic']}\n"
        "Other participants: " + ", ".join(a["name"] for a in session["agents"] if a["id"] != agent["id"])
    )
    if session["tone"]:
        system += (
            "\nThe session's tone direction follows. Adapt your personality, voice, attitude, "
            "and interaction style to it while retaining your distinct perspective:\n"
            f"<tone>\n{session['tone']}\n</tone>"
        )
    # Conservatively cap characters as well as message count; archived history stays intact.
    budget = max(0, 20000 - len(system) - 200)
    selected = []
    for message in reversed(recent[-30:]):
        content = f"{message['speaker']}: {message['content']}"
        if len(content) + 30 > budget:
            break
        budget -= len(content) + 30
        selected.append({"role": "assistant" if message["agent_id"] == agent["id"] else "user", "content": content})
    selected.reverse()
    return [{"role": "system", "content": system}, *selected,
            {"role": "user", "content": "It is your turn. Add your own contribution to the room."}]
