"""Interfaces the agent loop needs. Outer layers implement them."""

from __future__ import annotations

from contextlib import AbstractContextManager
from pathlib import Path
from typing import Protocol

from void_agent.domain.tool_call import ToolCall


class ModelError(Exception):
    """The model could not be reached or returned an error."""


class ChatModel(Protocol):
    def reply(self, messages: list[dict[str, str]]) -> str:
        """Return the next assistant message, or raise ModelError."""


class ToolExecutor(Protocol):
    root: Path

    def execute(self, call: ToolCall) -> str:
        """Run a tool call and return text for the model, including failures."""


class AgentView(Protocol):
    def task_started(self) -> None: ...
    def step_started(self, step: int) -> None: ...
    def thinking(self, step: int) -> AbstractContextManager: ...
    def reasoning(self, text: str, step: int) -> None: ...
    def tool_missing(self) -> None: ...
    def tool_started(self, name: str) -> None: ...
    def tool_finished(self, name: str, result: str) -> None: ...
    def model_failed(self, message: str) -> None: ...
    def task_completed(self, steps: int) -> None: ...
    def step_limit_reached(self, limit: int) -> None: ...
    def task_ended(self, tools_used: list[str]) -> None: ...
