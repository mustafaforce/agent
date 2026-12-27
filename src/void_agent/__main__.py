"""Composition root: builds the adapters and starts the prompt."""

from __future__ import annotations

from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel

from void_agent.application.agent import Agent
from void_agent.infrastructure.ollama_model import OllamaModel, list_models
from void_agent.infrastructure.toolbox import Toolbox
from void_agent.presentation.console_view import ConsoleView
from void_agent.presentation.repl import Repl, show_welcome

DEFAULT_MODEL = "qwen2.5-coder:7b"


def choose_model(console: Console) -> str:
    """Pick the default model if installed, else the first installed one."""
    available = list_models()
    if available is None:
        console.print(Panel(
            "[red]Cannot connect to Ollama.[/red]\n\n"
            "Start it with: [white]ollama serve[/white]\n"
            f"Then pull a model: [white]ollama pull {DEFAULT_MODEL}[/white]",
            title="[red]⚠ Ollama Not Running[/red]",
            border_style="red",
        ))
        return DEFAULT_MODEL
    if not available:
        return DEFAULT_MODEL

    model = DEFAULT_MODEL if DEFAULT_MODEL in available else available[0]
    console.print(f"[dim]Available models: {escape(', '.join(available))}[/dim]")
    console.print(f"[dim]Using: {escape(model)}[/dim]\n")
    return model


def main() -> None:
    console = Console()
    view = ConsoleView(console)

    def make_tools(root: Path) -> Toolbox:
        return Toolbox(root, view.confirm)

    show_welcome(console, DEFAULT_MODEL)
    agent = Agent(OllamaModel(choose_model(console)), make_tools(Path.cwd()), view)
    Repl(console, agent, OllamaModel, make_tools).run()


if __name__ == "__main__":
    main()
