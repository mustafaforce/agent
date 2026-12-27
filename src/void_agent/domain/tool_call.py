"""Core types shared by every layer."""

from __future__ import annotations

from typing import NamedTuple


class ToolError(Exception):
    """A tool call could not be parsed or completed; the message goes to the model."""


class ToolCall(NamedTuple):
    name: str
    arg: str              # text after "NAME:"
    body: list[str]       # reply lines after the call
    reasoning: str        # prose to show the user
