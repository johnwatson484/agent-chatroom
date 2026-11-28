import os
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    root: Path = ROOT
    ollama_url: str = "http://127.0.0.1:11434"
    timeout: float = 180
    turn_delay: float = 2
    port: int = 8000
    data_dir: Path | None = None

    def __post_init__(self):
        if self.timeout <= 0 or self.turn_delay < 0:
            raise ValueError("Timeout must be positive and turn delay cannot be negative.")
        if not 1 <= self.port <= 65535:
            raise ValueError("Port must be between 1 and 65535.")
        if not self.ollama_url.startswith(("http://", "https://")):
            raise ValueError("OLLAMA_BASE_URL must start with http:// or https://.")

    @property
    def database(self) -> Path:
        return (self.data_dir or self.root / "data") / "chatroom.sqlite3"

    @classmethod
    def from_env(cls):
        data_dir = os.getenv("CHATROOM_DATA_DIR")
        return cls(
            ollama_url=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/"),
            timeout=float(os.getenv("CHATROOM_TIMEOUT", "180")),
            turn_delay=float(os.getenv("CHATROOM_TURN_DELAY", "2")),
            port=int(os.getenv("CHATROOM_PORT", "8000")),
            data_dir=Path(data_dir).expanduser().resolve() if data_dir else None,
        )


def load_tone(root: Path) -> tuple[str, str | None]:
    try:
        # Bound both the file read and its contribution to the model context.
        with (root / "tone.txt").open(encoding="utf-8") as source:
            tone = source.read(8001).strip()
    except FileNotFoundError:
        return "", None
    except (OSError, UnicodeError) as exc:
        return "", f"Could not read tone.txt; using default personalities. {exc}"
    if len(tone) > 8000:
        return tone[:8000], "tone.txt exceeds 8,000 characters; only the first 8,000 are used."
    return tone, None
