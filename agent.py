#!/usr/bin/env python3
"""
╔══════════════════════════════════════════╗
║         VOID AGENT — Local Codex         ║
║   Reads. Thinks. Refactors. Executes.    ║
╚══════════════════════════════════════════╝

A fully agentic coding assistant that runs on your local Ollama model.
Supports: directory reading, code refactoring, file editing, code execution,
          multi-step reasoning, and conversation memory.
"""

import os
import re
import sys
import json
import shutil
import difflib
import subprocess
import traceback
from pathlib import Path
from datetime import datetime
from typing import Optional

try:
    import ollama
    from rich.console import Console
    from rich.panel import Panel
    from rich.syntax import Syntax
    from rich.table import Table
    from rich.text import Text
    from rich.rule import Rule
    from rich.prompt import Prompt
    from rich.live import Live
    from rich.spinner import Spinner
    from rich import box
except ImportError:
    print("Installing dependencies...")
    subprocess.run([sys.executable, "-m", "pip", "install", "rich", "ollama", "--break-system-packages", "-q"])
    import ollama
    from rich.console import Console
    from rich.panel import Panel
    from rich.syntax import Syntax
    from rich.table import Table
    from rich.text import Text
    from rich.rule import Rule
    from rich.prompt import Prompt
    from rich.live import Live
    from rich.spinner import Spinner
    from rich import box

console = Console()

# ─────────────────────────────────────────────
#  CONFIG
# ─────────────────────────────────────────────
DEFAULT_MODEL     = "qwen2.5-coder:7b"
MAX_STEPS         = 20
MAX_FILE_SIZE_KB  = 100   # skip files larger than this when reading dirs
BACKUP_DIR        = ".void_backups"

IGNORED_DIRS  = {".git", "node_modules", "__pycache__", ".venv", "venv",
                 "dist", "build", ".next", ".nuxt", "coverage", BACKUP_DIR}
IGNORED_FILES = {".DS_Store", "package-lock.json", "yarn.lock", "*.pyc"}

CODE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".c", ".cpp", ".go",
    ".rs", ".rb", ".php", ".cs", ".swift", ".kt", ".r", ".sh", ".bash",
    ".html", ".css", ".scss", ".json", ".yaml", ".yml", ".toml", ".md"
}

# ─────────────────────────────────────────────
#  SYSTEM PROMPT
# ─────────────────────────────────────────────
SYSTEM_PROMPT = """You are VOID, an elite autonomous coding agent. You are meticulous, 
intelligent, and thorough. You can read codebases, refactor code, fix bugs, 
write new features, and execute code — all by using structured tool calls.

## TOOLS YOU CAN USE

Call tools by writing them EXACTLY like this (one per message):

READ_DIR: /path/to/directory
  → Lists all files in a directory recursively

READ_FILE: /path/to/file.py
  → Reads the full contents of a file

WRITE_FILE: /path/to/file.py
```
<full file content here>
```
  → Writes (overwrites) a file completely

PATCH_FILE: /path/to/file.py
FIND:
```
<exact lines to find>
```
REPLACE:
```
<replacement lines>
```
  → Surgically replaces specific lines in a file (safer for small edits)

RUN_CODE: /path/to/file.py [args]
  → Executes a Python/JS/Shell file and returns output

RUN_SHELL: <command>
  → Runs any shell command (ls, grep, find, npm install, etc.)

SEARCH_CODE: <pattern> in /path/to/dir
  → Searches for a text pattern across all files in a directory

DONE
  → Signals task is complete

## RULES

1. Always READ before you WRITE — understand the code first
2. For refactoring: read → plan → patch (don't rewrite whole files unless needed)
3. After writing/patching: always RUN_CODE to verify it works
4. If execution fails: read the error, fix it, run again
5. Keep a mental model of what you've changed
6. Be surgical — minimize changes, maximize correctness
7. One tool call per message — wait for the result before proceeding
8. When done, summarize ALL changes made clearly

## OUTPUT FORMAT

Think step by step. Before each tool call, briefly state your reasoning (1-2 sentences).
Then write the tool call. Nothing else after the tool call — wait for the result.
"""

# ─────────────────────────────────────────────
#  TOOLS IMPLEMENTATION
# ─────────────────────────────────────────────

def tool_read_dir(path: str) -> str:
    """Recursively list directory contents with sizes."""
    p = Path(path).expanduser().resolve()
    if not p.exists():
        return f"ERROR: Path does not exist: {path}"
    if not p.is_dir():
        return f"ERROR: Not a directory: {path}"

    lines = [f"Directory: {p}\n"]
    total_files = 0
    total_size = 0

    def walk(directory: Path, indent: int = 0):
        nonlocal total_files, total_size
        try:
            entries = sorted(directory.iterdir(), key=lambda x: (x.is_file(), x.name))
        except PermissionError:
            return

        for entry in entries:
            if entry.name in IGNORED_DIRS or entry.name.startswith("."):
                if entry.name not in {".env", ".gitignore"}:
                    continue

            prefix = "  " * indent
            if entry.is_dir():
                if entry.name in IGNORED_DIRS:
                    lines.append(f"{prefix}📁 {entry.name}/ [skipped]")
                else:
                    lines.append(f"{prefix}📁 {entry.name}/")
                    walk(entry, indent + 1)
            elif entry.is_file():
                size = entry.stat().st_size
                total_files += 1
                total_size += size
                ext = entry.suffix.lower()
                icon = "📄" if ext in CODE_EXTENSIONS else "📎"
                size_str = f"{size/1024:.1f}KB" if size > 1024 else f"{size}B"
                lines.append(f"{prefix}{icon} {entry.name} ({size_str})")

    walk(p)
    lines.append(f"\nTotal: {total_files} files, {total_size/1024:.1f}KB")
    return "\n".join(lines)


def tool_read_file(path: str) -> str:
    """Read a file's contents."""
    p = Path(path).expanduser().resolve()
    if not p.exists():
        return f"ERROR: File not found: {path}"
    if not p.is_file():
        return f"ERROR: Not a file: {path}"

    size_kb = p.stat().st_size / 1024
    if size_kb > MAX_FILE_SIZE_KB:
        return f"WARNING: File is large ({size_kb:.0f}KB). Reading first 200 lines only.\n\n" + \
               "\n".join(p.read_text(errors="replace").splitlines()[:200])

    try:
        content = p.read_text(encoding="utf-8", errors="replace")
        lines = content.splitlines()
        numbered = "\n".join(f"{i+1:4d} │ {line}" for i, line in enumerate(lines))
        return f"File: {p} ({len(lines)} lines)\n\n{numbered}"
    except Exception as e:
        return f"ERROR reading file: {e}"


def tool_write_file(path: str, content: str) -> str:
    """Write content to a file, creating backup first."""
    p = Path(path).expanduser().resolve()

    # Create backup if file exists
    if p.exists():
        backup_dir = p.parent / BACKUP_DIR
        backup_dir.mkdir(exist_ok=True)
        timestamp = datetime.now().strftime("%H%M%S")
        backup_path = backup_dir / f"{p.name}.{timestamp}.bak"
        shutil.copy2(p, backup_path)

    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    lines = content.count("\n") + 1
    return f"✓ Written: {p} ({lines} lines)"


def tool_patch_file(path: str, find_text: str, replace_text: str) -> str:
    """Surgically patch a specific section of a file."""
    p = Path(path).expanduser().resolve()
    if not p.exists():
        return f"ERROR: File not found: {path}"

    original = p.read_text(encoding="utf-8")

    # Normalize line endings
    find_normalized = find_text.strip()
    if find_normalized not in original:
        # Try with flexible whitespace matching
        return f"ERROR: Could not find the specified text in {path}.\nMake sure the FIND block exactly matches the file content."

    # Backup
    backup_dir = p.parent / BACKUP_DIR
    backup_dir.mkdir(exist_ok=True)
    timestamp = datetime.now().strftime("%H%M%S")
    shutil.copy2(p, backup_dir / f"{p.name}.{timestamp}.bak")

    new_content = original.replace(find_normalized, replace_text.strip(), 1)
    p.write_text(new_content, encoding="utf-8")

    # Show diff summary
    old_lines = original.splitlines()
    new_lines = new_content.splitlines()
    diff = list(difflib.unified_diff(old_lines, new_lines, lineterm="", n=0))
    diff_summary = f"+{sum(1 for l in diff if l.startswith('+') and not l.startswith('+++'))} " \
                   f"-{sum(1 for l in diff if l.startswith('-') and not l.startswith('---'))} lines"
    return f"✓ Patched: {p} ({diff_summary})"


def tool_run_code(path: str, args: str = "") -> str:
    """Execute a code file and return output."""
    p = Path(path).expanduser().resolve()
    if not p.exists():
        return f"ERROR: File not found: {path}"

    ext = p.suffix.lower()
    runners = {
        ".py": ["python3"],
        ".js": ["node"],
        ".ts": ["ts-node"],
        ".sh": ["bash"],
        ".rb": ["ruby"],
        ".php": ["php"],
    }

    runner = runners.get(ext)
    if not runner:
        return f"ERROR: No runner configured for {ext} files"

    cmd = runner + [str(p)] + (args.split() if args else [])

    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=30, cwd=p.parent
        )
        output = []
        if result.stdout:
            output.append(f"STDOUT:\n{result.stdout}")
        if result.stderr:
            output.append(f"STDERR:\n{result.stderr}")
        output.append(f"Exit code: {result.returncode}")
        return "\n".join(output) if output else "(no output)"
    except subprocess.TimeoutExpired:
        return "ERROR: Execution timed out (30s)"
    except FileNotFoundError:
        return f"ERROR: Runner not found. Is {runner[0]} installed?"
    except Exception as e:
        return f"ERROR: {e}"


def tool_run_shell(command: str) -> str:
    """Run a shell command."""
    try:
        result = subprocess.run(
            command, shell=True, capture_output=True,
            text=True, timeout=30
        )
        output = []
        if result.stdout:
            output.append(result.stdout)
        if result.stderr:
            output.append(f"STDERR: {result.stderr}")
        if result.returncode != 0:
            output.append(f"Exit code: {result.returncode}")
        return "\n".join(output) if output else "(no output)"
    except subprocess.TimeoutExpired:
        return "ERROR: Command timed out (30s)"
    except Exception as e:
        return f"ERROR: {e}"


def tool_search_code(pattern: str, directory: str = ".") -> str:
    """Search for pattern across code files."""
    p = Path(directory).expanduser().resolve()
    if not p.exists():
        return f"ERROR: Directory not found: {directory}"

    results = []
    pattern_lower = pattern.lower()

    for filepath in p.rglob("*"):
        if any(part in IGNORED_DIRS for part in filepath.parts):
            continue
        if not filepath.is_file():
            continue
        if filepath.suffix.lower() not in CODE_EXTENSIONS:
            continue

        try:
            content = filepath.read_text(encoding="utf-8", errors="replace")
            lines = content.splitlines()
            matches = []
            for i, line in enumerate(lines, 1):
                if pattern_lower in line.lower():
                    matches.append(f"  Line {i:4d}: {line.rstrip()}")
            if matches:
                rel = filepath.relative_to(p)
                results.append(f"\n📄 {rel} ({len(matches)} matches)")
                results.extend(matches[:10])  # max 10 lines per file
                if len(matches) > 10:
                    results.append(f"  ... and {len(matches)-10} more")
        except Exception:
            continue

    if not results:
        return f"No matches found for '{pattern}' in {directory}"
    return f"Search results for '{pattern}':\n" + "\n".join(results)


# ─────────────────────────────────────────────
#  TOOL PARSER
# ─────────────────────────────────────────────

def parse_and_execute_tool(reply: str) -> Optional[tuple[str, str]]:
    """
    Parse the model's reply for a tool call and execute it.
    Returns (tool_name, result) or None if no tool found.
    """

    # READ_DIR
    if m := re.search(r"READ_DIR:\s*(.+)", reply):
        path = m.group(1).strip()
        result = tool_read_dir(path)
        return ("READ_DIR", result)

    # READ_FILE
    if m := re.search(r"READ_FILE:\s*(.+)", reply):
        path = m.group(1).strip()
        result = tool_read_file(path)
        return ("READ_FILE", result)

    # WRITE_FILE — content inside triple backticks
    if m := re.search(r"WRITE_FILE:\s*(.+?)\n```(?:\w+)?\n(.*?)```", reply, re.DOTALL):
        path = m.group(1).strip()
        content = m.group(2)
        result = tool_write_file(path, content)
        return ("WRITE_FILE", result)

    # PATCH_FILE
    if m := re.search(
        r"PATCH_FILE:\s*(.+?)\nFIND:\n```(?:\w+)?\n(.*?)```\nREPLACE:\n```(?:\w+)?\n(.*?)```",
        reply, re.DOTALL
    ):
        path = m.group(1).strip()
        find_text = m.group(2)
        replace_text = m.group(3)
        result = tool_patch_file(path, find_text, replace_text)
        return ("PATCH_FILE", result)

    # RUN_CODE
    if m := re.search(r"RUN_CODE:\s*(.+)", reply):
        parts = m.group(1).strip().split(None, 1)
        path = parts[0]
        args = parts[1] if len(parts) > 1 else ""
        result = tool_run_code(path, args)
        return ("RUN_CODE", result)

    # RUN_SHELL
    if m := re.search(r"RUN_SHELL:\s*(.+)", reply):
        command = m.group(1).strip()
        result = tool_run_shell(command)
        return ("RUN_SHELL", result)

    # SEARCH_CODE
    if m := re.search(r"SEARCH_CODE:\s*(.+?)\s+in\s+(.+)", reply):
        pattern = m.group(1).strip()
        directory = m.group(2).strip()
        result = tool_search_code(pattern, directory)
        return ("SEARCH_CODE", result)

    # DONE
    if re.search(r"\bDONE\b", reply):
        return ("DONE", "")

    return None


# ─────────────────────────────────────────────
#  DISPLAY HELPERS
# ─────────────────────────────────────────────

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


def display_welcome():
    console.print()
    console.print(Panel.fit(
        "[bold white]VOID[/bold white] [dim]—[/dim] [cyan]Autonomous Coding Agent[/cyan]\n"
        "[dim]Powered by your local Ollama model[/dim]\n\n"
        "[dim]Commands:[/dim]\n"
        "  [white]Type your task[/white] and press Enter\n"
        "  [white]/model <name>[/white] — switch model (default: llama3)\n"
        "  [white]/dir <path>[/white]  — set working directory\n"
        "  [white]/clear[/white]       — clear conversation\n"
        "  [white]/history[/white]     — show conversation length\n"
        "  [white]exit / quit[/white]  — exit agent",
        title="[bold cyan]⬡ VOID AGENT[/bold cyan]",
        border_style="cyan",
        padding=(1, 2),
    ))
    console.print()


def display_thinking(step: int):
    return console.status(
        f"[dim cyan]Step {step} — thinking...[/dim cyan]",
        spinner="dots",
        spinner_style="cyan"
    )


def display_agent_reply(text: str, step: int):
    """Print the agent's reasoning (non-tool-call text)."""
    # Strip out tool call lines to show only reasoning
    lines = []
    skip_block = False
    for line in text.splitlines():
        if any(line.strip().startswith(t) for t in
               ["READ_DIR:", "READ_FILE:", "WRITE_FILE:", "PATCH_FILE:",
                "RUN_CODE:", "RUN_SHELL:", "SEARCH_CODE:", "DONE"]):
            skip_block = True
        if line.strip().startswith("```") and skip_block:
            continue
        if not skip_block:
            lines.append(line)
        if skip_block and line.strip() == "```":
            skip_block = False

    reasoning = "\n".join(lines).strip()
    if reasoning:
        console.print(
            Panel(
                Text(reasoning, style="white"),
                title=f"[dim]Step {step} — Agent[/dim]",
                border_style="dim blue",
                padding=(0, 1),
            )
        )


def display_tool_call(tool_name: str, step: int):
    color = TOOL_COLORS.get(tool_name, "white")
    icon = TOOL_ICONS.get(tool_name, "•")
    console.print(f"  [{color}]{icon} {tool_name}[/{color}]", end=" ")


def display_tool_result(tool_name: str, result: str):
    color = TOOL_COLORS.get(tool_name, "white")

    # Truncate very long results for display
    lines = result.splitlines()
    if len(lines) > 50:
        display_result = "\n".join(lines[:50]) + f"\n... [{len(lines)-50} more lines]"
    else:
        display_result = result

    # Try syntax highlighting for code output
    ext_map = {"READ_FILE": "python", "RUN_CODE": "text", "RUN_SHELL": "bash"}

    console.print()  # newline after tool name
    console.print(
        Panel(
            display_result,
            border_style=f"dim {color}",
            padding=(0, 1),
        )
    )


def display_step_separator(step: int):
    console.print(Rule(f"[dim]step {step}[/dim]", style="dim"))


# ─────────────────────────────────────────────
#  AGENT CORE
# ─────────────────────────────────────────────

class VoidAgent:
    def __init__(self, model: str = DEFAULT_MODEL):
        self.model = model
        self.messages: list[dict] = []
        self.working_dir = Path.cwd()
        self.steps_taken = 0
        self.tools_used: list[str] = []

    def reset_conversation(self):
        self.messages = []
        self.steps_taken = 0
        self.tools_used = []

    def _call_model(self, messages: list[dict]) -> str:
        """Call the local Ollama model."""
        try:
            response = ollama.chat(
                model=self.model,
                messages=messages,
                options={"temperature": 0.3, "num_predict": 2048},
            )
            return response["message"]["content"]
        except ollama.ResponseError as e:
            if "model not found" in str(e).lower():
                return f"ERROR: Model '{self.model}' not found. Run: ollama pull {self.model}"
            raise
        except Exception as e:
            return f"ERROR calling model: {e}"

    def run_task(self, user_input: str):
        """Run the full agentic loop for a user task."""

        # Build messages
        if not self.messages:
            self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]

        # Inject working directory context
        context = f"Working directory: {self.working_dir}\n\nTask: {user_input}"
        self.messages.append({"role": "user", "content": context})

        console.print()
        console.print(Rule("[cyan]Agent Running[/cyan]", style="cyan"))

        task_done = False
        step = 0

        while step < MAX_STEPS and not task_done:
            step += 1
            self.steps_taken += 1
            display_step_separator(step)

            # Get model response
            with display_thinking(step):
                reply = self._call_model(self.messages)

            if reply.startswith("ERROR"):
                console.print(f"[red]{reply}[/red]")
                break

            # Add to memory
            self.messages.append({"role": "assistant", "content": reply})

            # Show reasoning
            display_agent_reply(reply, step)

            # Parse and execute tool
            tool_result = parse_and_execute_tool(reply)

            if tool_result is None:
                # No tool call — model is just talking, prompt it to act
                console.print("[dim yellow]  No tool call detected — nudging agent...[/dim yellow]")
                self.messages.append({
                    "role": "user",
                    "content": "Please make a tool call to proceed, or write DONE if finished."
                })
                continue

            tool_name, result = tool_result

            if tool_name == "DONE":
                console.print(f"\n[bold green]✅ Task Complete[/bold green] ({step} steps)")
                task_done = True
                break

            # Display tool execution
            self.tools_used.append(tool_name)
            display_tool_call(tool_name, step)
            display_tool_result(tool_name, result)

            # Feed result back to model
            self.messages.append({
                "role": "user",
                "content": f"Tool result:\n{result}\n\nContinue with the task."
            })

        if not task_done:
            console.print(f"\n[yellow]⚠ Reached max steps ({MAX_STEPS})[/yellow]")

        # Summary
        if self.tools_used:
            tool_counts: dict[str, int] = {}
            for t in self.tools_used:
                tool_counts[t] = tool_counts.get(t, 0) + 1
            summary_parts = [f"{icon} {name}×{count}" 
                           for name, count in tool_counts.items()
                           for icon in [TOOL_ICONS.get(name, "•")]]
            console.print(f"\n[dim]Tools used: {' · '.join(summary_parts)}[/dim]")

        console.print()


# ─────────────────────────────────────────────
#  MAIN LOOP
# ─────────────────────────────────────────────

def check_ollama():
    """Check if Ollama is running."""
    try:
        models = ollama.list()
        available = [m["name"] for m in models.get("models", [])]
        return True, available
    except Exception:
        return False, []


def main():
    display_welcome()

    # Check Ollama
    ok, available_models = check_ollama()
    if not ok:
        console.print(Panel(
            "[red]Cannot connect to Ollama.[/red]\n\n"
            "Start it with: [white]ollama serve[/white]\n"
            "Then pull a model: [white]ollama pull llama3[/white]",
            title="[red]⚠ Ollama Not Running[/red]",
            border_style="red",
        ))
        console.print("\n[dim]Running in demo mode — tool calls will be simulated.[/dim]\n")

    model = DEFAULT_MODEL

    if available_models:
        console.print(f"[dim]Available models: {', '.join(available_models)}[/dim]")
        if available_models:
            model = available_models[0].split(":")[0]
            console.print(f"[dim]Using: {model}[/dim]\n")

    agent = VoidAgent(model=model)

    # REPL
    while True:
        try:
            user_input = Prompt.ask("\n[bold cyan]you[/bold cyan]").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Goodbye.[/dim]")
            break

        if not user_input:
            continue

        lower = user_input.lower()

        if lower in ("exit", "quit", "q"):
            console.print("[dim]Goodbye.[/dim]")
            break

        elif lower.startswith("/model "):
            new_model = user_input[7:].strip()
            agent.model = new_model
            console.print(f"[cyan]Model set to: {new_model}[/cyan]")

        elif lower.startswith("/dir "):
            new_dir = Path(user_input[5:].strip()).expanduser().resolve()
            if new_dir.is_dir():
                agent.working_dir = new_dir
                console.print(f"[cyan]Working directory: {new_dir}[/cyan]")
            else:
                console.print(f"[red]Directory not found: {new_dir}[/red]")

        elif lower == "/clear":
            agent.reset_conversation()
            console.print("[cyan]Conversation cleared.[/cyan]")

        elif lower == "/history":
            msg_count = len(agent.messages)
            console.print(f"[cyan]Conversation: {msg_count} messages, {agent.steps_taken} steps taken[/cyan]")

        elif lower == "/help":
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

        else:
            try:
                agent.run_task(user_input)
            except KeyboardInterrupt:
                console.print("\n[yellow]Interrupted.[/yellow]")
            except Exception as e:
                console.print(f"\n[red]Error: {e}[/red]")
                if "--debug" in sys.argv:
                    traceback.print_exc()


if __name__ == "__main__":
    main()
