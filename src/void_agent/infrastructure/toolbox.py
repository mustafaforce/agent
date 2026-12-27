"""Routes tool calls to the file and command tools."""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import Callable

from void_agent.domain.parser import parse_patch, parse_search, parse_write
from void_agent.domain.tool_call import ToolCall, ToolError
from void_agent.infrastructure.command_tools import CommandTools
from void_agent.infrastructure.file_tools import FileTools
from void_agent.infrastructure.workspace import Workspace


class Toolbox:
    """Every tool for one working directory. confirm asks the user to allow an action."""

    def __init__(self, root: Path, confirm: Callable[[str, str], bool]):
        workspace = Workspace(root)
        self.root = workspace.root
        self._confirm = confirm
        files = FileTools(workspace, self._approve)
        self._commands = commands = CommandTools(workspace, self._approve)
        self._handlers: dict[str, Callable[[ToolCall], str]] = {
            "READ_DIR": lambda call: files.read_dir(call.arg),
            "READ_FILE": lambda call: files.read_file(call.arg),
            "WRITE_FILE": lambda call: files.write_file(call.arg, parse_write(call.body)),
            "PATCH_FILE": lambda call: files.patch_file(call.arg, *parse_patch(call.body)),
            "SEARCH_CODE": lambda call: files.search_code(*parse_search(call.arg)),
            "RUN_CODE": self._run_code,
            "RUN_SHELL": lambda call: commands.run_shell(call.arg),
        }

    def execute(self, call: ToolCall) -> str:
        """Run a tool call. Failures become text, so the model can react to them."""
        try:
            return self._handlers[call.name](call)
        except (ToolError, OSError, ValueError) as e:  # ValueError covers bad encoding
            return f"ERROR: {e}"

    def _run_code(self, call: ToolCall) -> str:
        path, _, args = call.arg.partition(" ")
        return self._commands.run_code(path, shlex.split(args))

    def _approve(self, action: str, detail: str) -> None:
        if not self._confirm(action, detail):
            raise ToolError("The user declined this action. Do not retry it; try another way.")
