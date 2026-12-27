"""Chat model adapter for a local Ollama server."""

from __future__ import annotations

import ollama

from void_agent.application.ports import ModelError


class OllamaModel:
    def __init__(self, name: str):
        self.name = name

    def reply(self, messages: list[dict[str, str]]) -> str:
        try:
            response = ollama.chat(
                model=self.name,
                messages=messages,
                options={"temperature": 0.3, "num_predict": 2048},
            )
        except ollama.ResponseError as e:
            if e.status_code == 404:
                raise ModelError(
                    f"Model '{self.name}' not found. Run: ollama pull {self.name}"
                ) from e
            raise ModelError(f"Ollama error: {e}") from e
        except Exception as e:  # the client lets several transport errors through
            raise ModelError(f"Could not call the model: {e}") from e
        return response["message"]["content"] or ""


def list_models() -> list[str] | None:
    """Return installed model names, or None if Ollama cannot be reached."""
    try:
        return [m.model for m in ollama.list().models if m.model]
    except (ConnectionError, ollama.ResponseError):
        return None
