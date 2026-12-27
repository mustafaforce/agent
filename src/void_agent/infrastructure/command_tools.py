"""Tools that run code and shell commands."""

from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
from pathlib import Path
from typing import Callable

from void_agent.domain.tool_call import ToolError
from void_agent.infrastructure.workspace import Workspace

COMMAND_TIMEOUT = 30  # seconds

RUNNERS = {
    ".py": "python3", ".js": "node", ".ts": "ts-node",
    ".sh": "bash", ".rb": "ruby", ".php": "php",
}


class CommandTools:
    def __init__(self, workspace: Workspace, approve: Callable[[str, str], None]):
        self._workspace = workspace
        self._approve = approve  # raises ToolError if the user declines

    def run_code(self, path: str, args: list[str]) -> str:
        """Execute a code file and return its output."""
        p = self._workspace.resolve_file(path)
        runner = RUNNERS.get(p.suffix.lower())
        if not runner:
            raise ToolError(f"No runner configured for {p.suffix} files")
        if not shutil.which(runner):
            raise ToolError(f"Runner not found. Is {runner} installed?")

        command = [runner, str(p), *args]
        self._approve("Run code", shlex.join(command))
        return _run(command, cwd=p.parent)

    def run_shell(self, command: str) -> str:
        """Run a shell command in the working directory."""
        self._approve("Run shell command", command)
        return _run(command, cwd=self._workspace.root)


def _run(command: str | list[str], cwd: Path) -> str:
    """Run a command (a string goes through the shell) and return its output."""
    process = subprocess.Popen(
        command, shell=isinstance(command, str), cwd=cwd,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
        start_new_session=True,  # own process group, so children can be stopped too
    )
    try:
        stdout, stderr = process.communicate(timeout=COMMAND_TIMEOUT)
    except BaseException as e:  # includes Ctrl-C, which no longer reaches the child
        _kill_tree(process)
        process.communicate()
        if isinstance(e, subprocess.TimeoutExpired):
            raise ToolError(f"Command timed out ({COMMAND_TIMEOUT}s)") from e
        raise

    output = []
    if stdout:
        output.append(f"STDOUT:\n{stdout}")
    if stderr:
        output.append(f"STDERR:\n{stderr}")
    output.append(f"Exit code: {process.returncode}")
    return "\n".join(output)


def _kill_tree(process: subprocess.Popen) -> None:
    if os.name != "posix":
        process.kill()
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass  # already gone
