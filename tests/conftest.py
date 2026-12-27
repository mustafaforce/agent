"""Fixtures: a scripted model drives the real loop, parser, tools and view."""

import ollama
import pytest
from rich.console import Console

from void_agent.application.agent import Agent
from void_agent.infrastructure.ollama_model import OllamaModel
from void_agent.infrastructure.toolbox import Toolbox
from void_agent.presentation.console_view import ConsoleView


class Session:
    """Runs an agent task with scripted model replies and approval answers."""

    def __init__(self, root, monkeypatch):
        self.root = root
        self.approve = "y"
        self.prompts = 0
        self._view = ConsoleView(Console())
        self.agent = Agent(OllamaModel("test-model"), self._toolbox(root), self._view)
        self._replies = iter(())
        monkeypatch.setattr(ollama, "chat", self._chat)
        monkeypatch.setattr("builtins.input", self._input)

    def _toolbox(self, root):
        return Toolbox(root, self._view.confirm)

    def change_dir(self, root):
        self.agent.tools = self._toolbox(root)

    def _chat(self, **_):
        reply = next(self._replies, "DONE")
        if isinstance(reply, Exception):
            raise reply
        return {"message": {"content": reply}}

    def _input(self, *_):
        self.prompts += 1
        if isinstance(self.approve, BaseException):
            raise self.approve
        return self.approve

    def run(self, *replies):
        """Run one task and return the messages the agent sent after the task."""
        self._replies = iter(replies)
        self.agent.run_task("task")
        return [m["content"] for m in self.agent.messages if m["role"] == "user"][1:]


@pytest.fixture
def root(tmp_path):
    path = tmp_path / "project"
    path.mkdir()
    return path


@pytest.fixture
def session(root, monkeypatch):
    return Session(root, monkeypatch)
