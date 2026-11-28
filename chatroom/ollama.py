import httpx


class OllamaError(Exception):
    pass


class Ollama:
    def __init__(self, base_url: str, timeout: float, transport=None):
        self.client = httpx.AsyncClient(base_url=base_url.rstrip("/") + "/", timeout=timeout, transport=transport)

    async def request(self, method: str, path: str, **kwargs):
        try:
            response = await self.client.request(method, path, **kwargs)
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError("Expected a JSON object")
            if result.get("error"):
                raise OllamaError(str(result["error"]))
            return result
        except httpx.TimeoutException as exc:
            raise OllamaError("Ollama took too long to respond. Check the model or increase CHATROOM_TIMEOUT.") from exc
        except httpx.HTTPStatusError as exc:
            try:
                detail = str(exc.response.json().get("error", ""))[:500]
            except (ValueError, AttributeError):
                detail = exc.response.text[:200]
            raise OllamaError(f"Ollama returned HTTP {exc.response.status_code}. {detail}") from exc
        except httpx.RequestError as exc:
            raise OllamaError("Cannot reach Ollama. Start it with `ollama serve` and check OLLAMA_BASE_URL.") from exc
        except (ValueError, TypeError) as exc:
            raise OllamaError("Ollama returned an invalid JSON response.") from exc

    async def models(self) -> list[str]:
        data = await self.request("GET", "api/tags", timeout=10)
        models = data.get("models")
        if not isinstance(models, list) or any(not isinstance(m, dict) or not isinstance(m.get("name"), str) for m in models):
            raise OllamaError("Ollama returned an invalid model list.")
        return sorted({m["name"] for m in models})

    async def chat(self, model: str, messages: list[dict]) -> str:
        data = await self.request("POST", "api/chat", json={
            "model": model, "messages": messages, "stream": False, "think": False,
            "keep_alive": "5m", "options": {"num_ctx": 8192, "num_predict": 512, "temperature": 0.85},
        })
        message = data.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise OllamaError("Ollama returned an empty or malformed reply. Check that the selected model supports chat.")
        # Ollama's separate `thinking` field is deliberately not part of the room.
        return content.strip()

    async def close(self):
        await self.client.aclose()
