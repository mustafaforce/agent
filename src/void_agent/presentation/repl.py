"""Interactive prompt: slash commands and tasks."""

from __future__ import annotations

import sys
import traceback
from pathlib import Path
from typing import Callable

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Prompt

from void_agent.application.agent import Agent
from void_agent.application.ports import ChatModel, ToolExecutor


def show_welcome(console: Console, default_model: str) -> None:
    console.print()
    console.print(Panel.fit(
        "[bold white]VOID[/bold white] [dim]—[/dim] [cyan]Autonomous Coding Agent[/cyan]\n"
        "[dim]Powered by your local Ollama model[/dim]\n\n"
        "[dim]Commands:[/dim]\n"
        "  [white]Type your task[/white] and press Enter\n"
        f"  [white]/model <name>[/white] — switch model (default: {default_model})\n"
        "  [white]/dir <path>[/white]  — set working directory\n"
        "  [white]/clear[/white]       — clear conversation\n"
        "  [white]/history[/white]     — show conversation length\n"
        "  [white]exit / quit[/white]  — exit agent",
        title="[bold cyan]⬡ VOID AGENT[/bold cyan]",
        border_style="cyan",
        padding=(1, 2),
    ))
    console.print()


def show_help(console: Console) -> None:
    console.print(Panel(
        "Commands:\n"
        "  [white]/model <name>[/white]  — switch Ollama model\n"
        "  [white]/dir <path>[/white]    — set working directory\n"
        "  [white]/clear[/white]         — clear conversation memory\n"
        "  [white]/history[/white]       — show conversation stats\n"
        "  [white]exit[/white]           — quit\n\n"
        "Example tasks:\n"
        "  'Read this directory and explain the codebase'\n"
        "  'Refactor app.py to use async/await'\n"
        "  'Find all TODO comments in src/'\n"
        "  'Fix the bug in utils.py and run the tests'\n"
        "  'Write a bubble sort and test it'",
        title="[cyan]Help[/cyan]",
        border_style="cyan",
    ))


class Repl:
    def __init__(
        self,
        console: Console,
        agent: Agent,
        make_model: Callable[[str], ChatModel],
        make_tools: Callable[[Path], ToolExecutor],
    ):
        self._console = console
        self._agent = agent
        self._make_model = make_model
        self._make_tools = make_tools

    def run(self) -> None:
        """Read and handle input until the user exits."""
        while True:
            try:
                line = Prompt.ask("\n[bold cyan]you[/bold cyan]", console=self._console).strip()
            except (EOFError, KeyboardInterrupt):
                self._console.print()
                break
            if line.lower() in {"exit", "quit", "q"}:
                break
            if line:
                self._handle(line)
        self._console.print("[dim]Goodbye.[/dim]")

    def _handle(self, line: str) -> None:
        command, _, arg = line.partition(" ")
        command, arg = command.lower(), arg.strip()

        if command == "/model" and arg:
            self._agent.model = self._make_model(arg)
            self._console.print(f"[cyan]Model set to: {escape(arg)}[/cyan]")
        elif command == "/dir" and arg:
            self._change_dir(arg)
        elif line.lower() == "/clear":
            self._agent.reset()
            self._console.print("[cyan]Conversation cleared.[/cyan]")
        elif line.lower() == "/history":
            self._console.print(
                f"[cyan]Conversation: {len(self._agent.messages)} messages, "
                f"{self._agent.steps_taken} steps taken[/cyan]"
            )
        elif line.lower() == "/help":
            show_help(self._console)
        else:
            self._run_task(line)

    def _change_dir(self, path: str) -> None:
        directory = Path(path).expanduser().resolve()
        shown = escape(str(directory))
        if directory.is_dir():
            self._agent.tools = self._make_tools(directory)
            self._console.print(f"[cyan]Working directory: {shown}[/cyan]")
        else:
            self._console.print(f"[red]Directory not found: {shown}[/red]")

    def _run_task(self, task: str) -> None:
        try:
            self._agent.run_task(task)
        except KeyboardInterrupt:
            self._console.print("\n[yellow]Interrupted.[/yellow]")
        except Exception as e:  # noqa: BLE001 - keep the prompt alive
            self._console.print(f"\n[red]Error: {escape(str(e))}[/red]")
            if "--debug" in sys.argv:
                traceback.print_exc()
