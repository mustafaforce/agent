"""Terminal output and approval prompts."""

from __future__ import annotations

import re
from collections import Counter
from contextlib import AbstractContextManager

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.rule import Rule
from rich.text import Text

MAX_RESULT_LINES = 50

TOOL_COLORS = {
    "READ_DIR":    "cyan",
    "READ_FILE":   "blue",
    "WRITE_FILE":  "green",
    "PATCH_FILE":  "yellow",
    "RUN_CODE":    "magenta",
    "RUN_SHELL":   "red",
    "SEARCH_CODE": "cyan",
    "DONE":        "bright_green",
}

TOOL_ICONS = {
    "READ_DIR":    "📁",
    "READ_FILE":   "📖",
    "WRITE_FILE":  "💾",
    "PATCH_FILE":  "🔧",
    "RUN_CODE":    "▶",
    "RUN_SHELL":   "💻",
    "SEARCH_CODE": "🔍",
    "DONE":        "✅",
}

# Terminal escapes and bidirectional marks can disguise what is being approved.
UNSAFE_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def literal(text: str, style: str = "") -> Text:
    """Text shown as is: no Rich markup, and control characters made visible."""
    return Text(UNSAFE_CHARS.sub(lambda m: ascii(m[0])[1:-1], text), style=style)


class ConsoleView:
    """Shows the agent's progress and asks the user to approve actions."""

    def __init__(self, console: Console):
        self._console = console

    def confirm(self, action: str, detail: str) -> bool:
        """Show an action in full and ask the user. Anything but yes declines."""
        self._console.print()
        self._console.print(Panel(literal(detail), title=literal(action), border_style="yellow"))
        try:
            answer = Prompt.ask(
                "[yellow]Allow?[/yellow] (y/N)", default="n", show_default=False,
                console=self._console,
            )
        except EOFError:
            return False
        return answer.strip().lower() in {"y", "yes"}

    def task_started(self) -> None:
        self._console.print()
        self._console.print(Rule("[cyan]Agent Running[/cyan]", style="cyan"))

    def step_started(self, step: int) -> None:
        self._console.print(Rule(f"[dim]step {step}[/dim]", style="dim"))

    def thinking(self, step: int) -> AbstractContextManager:
        return self._console.status(
            f"[dim cyan]Step {step} — thinking...[/dim cyan]",
            spinner="dots",
            spinner_style="cyan",
        )

    def reasoning(self, text: str, step: int) -> None:
        if text:
            self._console.print(
                Panel(
                    literal(text, style="white"),
                    title=f"[dim]Step {step} — Agent[/dim]",
                    border_style="dim blue",
                    padding=(0, 1),
                )
            )

    def tool_missing(self) -> None:
        self._console.print(
            "[dim yellow]  No tool call detected — nudging agent...[/dim yellow]"
        )

    def tool_started(self, name: str) -> None:
        color = TOOL_COLORS[name]
        self._console.print(f"  [{color}]{TOOL_ICONS[name]} {name}[/{color}]")

    def tool_finished(self, name: str, result: str) -> None:
        lines = result.splitlines()
        if len(lines) > MAX_RESULT_LINES:
            hidden = len(lines) - MAX_RESULT_LINES
            result = "\n".join(lines[:MAX_RESULT_LINES]) + f"\n... [{hidden} more lines]"
        self._console.print(
            Panel(literal(result), border_style=f"dim {TOOL_COLORS[name]}", padding=(0, 1))
        )

    def model_failed(self, message: str) -> None:
        self._console.print(literal(message, style="red"))

    def task_completed(self, steps: int) -> None:
        self._console.print(f"\n[bold green]✅ Task Complete[/bold green] ({steps} steps)")

    def step_limit_reached(self, limit: int) -> None:
        self._console.print(f"\n[yellow]⚠ Reached max steps ({limit})[/yellow]")

    def task_ended(self, tools_used: list[str]) -> None:
        if tools_used:
            summary = " · ".join(
                f"{TOOL_ICONS[name]} {name}×{count}" for name, count in Counter(tools_used).items()
            )
            self._console.print(f"\n[dim]Tools used: {summary}[/dim]")
        self._console.print()
