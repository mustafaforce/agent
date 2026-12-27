"""
╔══════════════════════════════════════════╗
║         VOID AGENT — Local Codex         ║
║   Reads. Thinks. Refactors. Executes.    ║
╚══════════════════════════════════════════╝

A fully agentic coding assistant that runs on your local Ollama model.
Supports: directory reading, code refactoring, file editing, code execution,
          multi-step reasoning, and conversation memory.

Install: pip install .    Run: void-agent
"""

from __future__ import annotations

import difflib
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import traceback
from collections import Counter
from datetime import datetime
from itertools import dropwhile, islice
from pathlib import Path
from typing import Callable, NamedTuple

import ollama
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Prompt
from rich.rule import Rule
from rich.text import Text

console = Console()

# ─────────────────────────────────────────────
#  CONFIG
# ─────────────────────────────────────────────
DEFAULT_MODEL     = "qwen2.5-coder:7b"
MAX_STEPS         = 20
COMMAND_TIMEOUT   = 30    # seconds
MAX_FILE_SIZE_KB  = 100   # skip files larger than this when reading dirs
BACKUP_DIR        = ".void_backups"

IGNORED_DIRS  = {".git", "node_modules", "__pycache__", ".venv", "venv",
                 "dist", "build", ".next", ".nuxt", "coverage", BACKUP_DIR}
IGNORED_FILES = {".DS_Store", "package-lock.json", "yarn.lock"}

CODE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".c", ".cpp", ".go",
    ".rs", ".rb", ".php", ".cs", ".swift", ".kt", ".r", ".sh", ".bash",
    ".html", ".css", ".scss", ".json", ".yaml", ".yml", ".toml", ".md"
}

RUNNERS = {
    ".py": "python3", ".js": "node", ".ts": "ts-node",
    ".sh": "bash", ".rb": "ruby", ".php": "php",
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
  → Signals task is complete (write it on its own line)

If file content itself contains ``` lines, wrap it in ```` (four backticks).
Paths are relative to the working directory. Paths outside it are rejected.
The user approves every write and command. If one is declined, do not repeat it.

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
#  TOOL CALL PARSER
# ─────────────────────────────────────────────

class ToolError(Exception):
    """A tool call could not be parsed or completed; the message goes to the model."""


class ToolCall(NamedTuple):
    name: str
    arg: str              # text after "NAME:"
    body: list[str]       # reply lines after the call
    reasoning: str        # prose to show the user


CALL_LINE = re.compile(
    r"\s*(READ_DIR|READ_FILE|WRITE_FILE|PATCH_FILE|RUN_CODE|RUN_SHELL|SEARCH_CODE):\s*(\S.*)"
)
DONE_LINE = re.compile(r"\W*DONE(?:\W*|:.*)")
FENCE_LINE = re.compile(r"(`{3,})([^`]*)")


def parse_tool_call(reply: str) -> ToolCall | None:
    """Return the first tool call in the reply. Calls must start their own line."""
    lines = reply.split("\n")
    for i, line in enumerate(lines):
        if m := CALL_LINE.fullmatch(line):
            return ToolCall(m[1], m[2].strip(), lines[i + 1:], "\n".join(lines[:i]).strip())
        if DONE_LINE.fullmatch(line):
            # The model's summary may come before or after DONE.
            return ToolCall("DONE", "", [], "\n".join(lines[:i] + lines[i + 1:]).strip())
    return None


def read_block(lines: list[str]) -> tuple[str, list[str]]:
    """
    Read a fenced block at the start of lines; return (content, remaining lines).

    Inner fences with a language tag nest. An inner fence without one looks the
    same as the closing fence, so callers must check the remaining lines.
    """
    lines = skip_blank(lines)
    opening = FENCE_LINE.fullmatch(lines[0]) if lines else None
    if not opening:
        raise ToolError("Expected a ``` block right after the tool call.")

    depth = 1
    for i, line in enumerate(lines[1:], 1):
        fence = FENCE_LINE.fullmatch(line)
        if not fence or len(fence[1]) < len(opening[1]):
            continue
        depth += 1 if fence[2].strip() else -1
        if depth == 0:
            return "".join(f"{text}\n" for text in lines[1:i]), lines[i + 1:]
    raise ToolError("The ``` block is not closed. Nothing was changed.")


def reject_stray_fence(lines: list[str]) -> None:
    """Refuse a block that may have been cut short by a fence inside its content."""
    for line in lines:
        if CALL_LINE.fullmatch(line):
            return
        if FENCE_LINE.fullmatch(line):
            raise ToolError(
                "The content contains ``` lines, so its end is unclear. Nothing was changed. "
                "Repeat the call with ```` (four backticks) around the content."
            )


def skip_blank(lines: list[str]) -> list[str]:
    return list(dropwhile(lambda line: not line.strip(), lines))


def expect_label(lines: list[str], label: str) -> list[str]:
    lines = skip_blank(lines)
    if not lines or lines[0].strip() != label:
        raise ToolError(f"PATCH_FILE needs a {label} line followed by a ``` block.")
    return lines[1:]


# ─────────────────────────────────────────────
#  TOOLS IMPLEMENTATION
# ─────────────────────────────────────────────

class Tools:
    """File and command tools for one working directory."""

    def __init__(self, root: Path, confirm: Callable[[str, str], bool]):
        self.root = root.resolve()
        self._confirm = confirm
        self._handlers: dict[str, Callable[[ToolCall], str]] = {
            "READ_DIR":    lambda call: self.read_dir(call.arg),
            "READ_FILE":   lambda call: self.read_file(call.arg),
            "WRITE_FILE":  self._write_call,
            "PATCH_FILE":  self._patch_call,
            "RUN_CODE":    self._run_code_call,
            "RUN_SHELL":   lambda call: self.run_shell(call.arg),
            "SEARCH_CODE": self._search_call,
        }

    def execute(self, call: ToolCall) -> str:
        """Run a tool call. Failures become text, so the model can react to them."""
        try:
            return self._handlers[call.name](call)
        except (ToolError, OSError, ValueError) as e:  # ValueError covers bad encoding
            return f"ERROR: {e}"

    # Call decoding

    def _write_call(self, call: ToolCall) -> str:
        content, rest = read_block(call.body)
        reject_stray_fence(rest)
        return self.write_file(call.arg, content)

    def _patch_call(self, call: ToolCall) -> str:
        find, rest = read_block(expect_label(call.body, "FIND:"))
        replace, rest = read_block(expect_label(rest, "REPLACE:"))
        reject_stray_fence(rest)
        return self.patch_file(call.arg, find, replace)

    def _run_code_call(self, call: ToolCall) -> str:
        path, _, args = call.arg.partition(" ")
        return self.run_code(path, shlex.split(args))

    def _search_call(self, call: ToolCall) -> str:
        pattern, separator, directory = call.arg.rpartition(" in ")
        if not separator:
            pattern, directory = call.arg, "."
        return self.search_code(pattern.strip(), directory.strip())

    # Guards

    def _resolve(self, path: str) -> Path:
        """Resolve a path, following links, and require it to be inside the root."""
        resolved = (self.root / Path(path).expanduser()).resolve()
        if not resolved.is_relative_to(self.root):
            raise ToolError(f"{path} is outside the working directory {self.root}")
        return resolved

    def _resolve_file(self, path: str) -> Path:
        p = self._resolve(path)
        if not p.is_file():
            raise ToolError(f"File not found: {path}")
        return p

    def _resolve_dir(self, path: str) -> Path:
        p = self._resolve(path)
        if not p.is_dir():
            raise ToolError(f"Directory not found: {path}")
        return p

    def _require_approval(self, action: str, detail: str) -> None:
        if not self._confirm(action, detail):
            raise ToolError("The user declined this action. Do not retry it; try another way.")

    # Tools

    def read_dir(self, path: str) -> str:
        """Recursively list directory contents with sizes."""
        root = self._resolve_dir(path)
        lines = [f"Directory: {root}\n"]
        total_files = 0
        total_size = 0

        def walk(directory: Path, indent: int) -> None:
            nonlocal total_files, total_size
            try:
                with os.scandir(directory) as scan:
                    entries = sorted(scan, key=lambda e: (not e.is_dir(), e.name))
            except PermissionError:
                return

            prefix = "  " * indent
            for entry in entries:
                if entry.name.startswith(".") and entry.name not in {".env", ".gitignore"}:
                    continue
                if entry.is_symlink():
                    lines.append(f"{prefix}🔗 {entry.name} [link, not followed]")
                elif entry.is_dir():
                    skipped = entry.name in IGNORED_DIRS
                    lines.append(f"{prefix}📁 {entry.name}/{' [skipped]' if skipped else ''}")
                    if not skipped:
                        walk(Path(entry.path), indent + 1)
                elif entry.is_file():
                    size = entry.stat().st_size
                    total_files += 1
                    total_size += size
                    is_code = Path(entry.name).suffix.lower() in CODE_EXTENSIONS
                    size_str = f"{size/1024:.1f}KB" if size > 1024 else f"{size}B"
                    lines.append(f"{prefix}{'📄' if is_code else '📎'} {entry.name} ({size_str})")

        walk(root, 0)
        lines.append(f"\nTotal: {total_files} files, {total_size/1024:.1f}KB")
        return "\n".join(lines)

    def read_file(self, path: str) -> str:
        """Read a file's contents; only the start of a large file."""
        p = self._resolve_file(path)
        size_kb = p.stat().st_size / 1024
        with p.open(encoding="utf-8", errors="replace") as f:
            if size_kb > MAX_FILE_SIZE_KB:
                head = "".join(islice(f, 200))
                return f"WARNING: File is large ({size_kb:.0f}KB). First 200 lines only.\n\n{head}"
            numbered = [f"{i:4d} │ {line}" for i, line in enumerate(f, 1)]
        return f"File: {p} ({len(numbered)} lines)\n\n{''.join(numbered)}"

    def write_file(self, path: str, content: str) -> str:
        """Write content to a file, creating a backup first."""
        p = self._resolve(path)
        original = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        self._save(p, original, content)
        return f"✓ Written: {p} ({len(content.splitlines())} lines)"

    def patch_file(self, path: str, find: str, replace: str) -> str:
        """Replace the first occurrence of find in a file."""
        p = self._resolve_file(path)
        if not find.strip():
            raise ToolError("The FIND block is empty.")

        original = p.read_text(encoding="utf-8")
        if find not in original:
            # The match may end mid-line or on a last line without a newline.
            find, replace = find.removesuffix("\n"), replace.removesuffix("\n")
            if find not in original:
                raise ToolError(
                    f"Could not find the specified text in {path}. "
                    "Make sure the FIND block exactly matches the file content."
                )

        added, removed = self._save(p, original, original.replace(find, replace, 1))
        return f"✓ Patched: {p} (+{added} -{removed} lines)"

    def _save(self, p: Path, original: str, content: str) -> tuple[int, int]:
        """Get approval for the diff, back up, and write. Return (added, removed)."""
        name = str(p.relative_to(self.root))
        diff = list(difflib.unified_diff(
            original.splitlines(), content.splitlines(), name, name, lineterm=""
        ))
        self._require_approval(f"Write {name}", "\n".join(diff) or "(no line changes)")

        if p.exists():
            backup_dir = p.parent / BACKUP_DIR
            backup_dir.mkdir(exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            shutil.copy2(p, backup_dir / f"{p.name}.{timestamp}.bak")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

        changes = [line[0] for line in diff[2:]]  # skip the ---/+++ header
        return changes.count("+"), changes.count("-")

    def run_code(self, path: str, args: list[str]) -> str:
        """Execute a code file and return its output."""
        p = self._resolve_file(path)
        runner = RUNNERS.get(p.suffix.lower())
        if not runner:
            raise ToolError(f"No runner configured for {p.suffix} files")
        if not shutil.which(runner):
            raise ToolError(f"Runner not found. Is {runner} installed?")

        command = [runner, str(p), *args]
        self._require_approval("Run code", shlex.join(command))
        return run_command(command, cwd=p.parent)

    def run_shell(self, command: str) -> str:
        """Run a shell command in the working directory."""
        self._require_approval("Run shell command", command)
        return run_command(command, cwd=self.root)

    def search_code(self, pattern: str, directory: str) -> str:
        """Search code files for text, ignoring case."""
        root = self._resolve_dir(directory)
        needle = pattern.lower()
        results: list[str] = []

        for parent, dirs, files in os.walk(root):
            # Prune in place, so ignored trees are never read.
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
            for name in sorted(files):
                filepath = Path(parent, name)
                if (name in IGNORED_FILES or filepath.suffix.lower() not in CODE_EXTENSIONS
                        or filepath.is_symlink()):
                    continue
                try:
                    with filepath.open(encoding="utf-8", errors="replace") as f:
                        matches = [f"  Line {i:4d}: {line.rstrip()}"
                                   for i, line in enumerate(f, 1) if needle in line.lower()]
                except OSError:
                    continue
                if matches:
                    results.append(f"\n📄 {filepath.relative_to(root)} ({len(matches)} matches)")
                    results.extend(matches[:10])
                    if len(matches) > 10:
                        results.append(f"  ... and {len(matches) - 10} more")

        if not results:
            return f"No matches found for '{pattern}' in {directory}"
        return f"Search results for '{pattern}':\n" + "\n".join(results)


def run_command(command: str | list[str], cwd: Path) -> str:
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
        kill_tree(process)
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


def kill_tree(process: subprocess.Popen) -> None:
    if os.name != "posix":
        process.kill()
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass  # already gone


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


# Terminal escapes and bidirectional marks can disguise what is being approved.
UNSAFE_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def literal(text: str, style: str = "") -> Text:
    """Text shown as is: no Rich markup, and control characters made visible."""
    return Text(UNSAFE_CHARS.sub(lambda m: ascii(m[0])[1:-1], text), style=style)


def ask_approval(action: str, detail: str) -> bool:
    """Show an action in full and ask the user. Anything but yes declines."""
    console.print()
    console.print(Panel(literal(detail), title=literal(action), border_style="yellow"))
    try:
        answer = Prompt.ask("[yellow]Allow?[/yellow] (y/N)", default="n", show_default=False)
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}


def display_welcome():
    console.print()
    console.print(Panel.fit(
        "[bold white]VOID[/bold white] [dim]—[/dim] [cyan]Autonomous Coding Agent[/cyan]\n"
        "[dim]Powered by your local Ollama model[/dim]\n\n"
        "[dim]Commands:[/dim]\n"
        "  [white]Type your task[/white] and press Enter\n"
        f"  [white]/model <name>[/white] — switch model (default: {DEFAULT_MODEL})\n"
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


def display_reasoning(text: str, step: int):
    if text:
        console.print(
            Panel(
                literal(text, style="white"),
                title=f"[dim]Step {step} — Agent[/dim]",
                border_style="dim blue",
                padding=(0, 1),
            )
        )


def display_tool_call(tool_name: str):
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

    console.print()  # newline after tool name
    console.print(
        Panel(
            literal(display_result),
            border_style=f"dim {color}",
            padding=(0, 1),
        )
    )


def display_step_separator(step: int):
    console.print(Rule(f"[dim]step {step}[/dim]", style="dim"))


# ─────────────────────────────────────────────
#  AGENT CORE
# ─────────────────────────────────────────────

class ModelError(Exception):
    """The model could not be reached or returned an error."""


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
        except ollama.ResponseError as e:
            if e.status_code == 404:
                raise ModelError(
                    f"Model '{self.model}' not found. Run: ollama pull {self.model}"
                ) from e
            raise ModelError(f"Ollama error: {e}") from e
        except Exception as e:  # the client lets several transport errors through
            raise ModelError(f"Could not call the model: {e}") from e
        return response["message"]["content"] or ""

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

        tools = Tools(self.working_dir, ask_approval)

        for step in range(1, MAX_STEPS + 1):
            self.steps_taken += 1
            display_step_separator(step)

            try:
                with display_thinking(step):
                    reply = self._call_model(self.messages)
            except ModelError as e:
                console.print(literal(str(e), style="red"))
                break

            self.messages.append({"role": "assistant", "content": reply})
            call = parse_tool_call(reply)
            display_reasoning(call.reasoning if call else reply, step)

            if call is None:
                # No tool call — model is just talking, prompt it to act
                console.print("[dim yellow]  No tool call detected — nudging agent...[/dim yellow]")
                self.messages.append({
                    "role": "user",
                    "content": "Please make a tool call to proceed, or write DONE if finished."
                })
                continue

            if call.name == "DONE":
                console.print(f"\n[bold green]✅ Task Complete[/bold green] ({step} steps)")
                break

            self.tools_used.append(call.name)
            display_tool_call(call.name)
            result = tools.execute(call)
            display_tool_result(call.name, result)

            # Feed result back to model
            self.messages.append({
                "role": "user",
                "content": f"Tool result:\n{result}\n\nContinue with the task."
            })
        else:
            console.print(f"\n[yellow]⚠ Reached max steps ({MAX_STEPS})[/yellow]")

        # Summary
        if self.tools_used:
            summary_parts = [f"{TOOL_ICONS[name]} {name}×{count}"
                             for name, count in Counter(self.tools_used).items()]
            console.print(f"\n[dim]Tools used: {' · '.join(summary_parts)}[/dim]")

        console.print()


# ─────────────────────────────────────────────
#  MAIN LOOP
# ─────────────────────────────────────────────

def list_models() -> list[str] | None:
    """Return installed model names, or None if Ollama cannot be reached."""
    try:
        return [m.model for m in ollama.list().models if m.model]
    except (ConnectionError, ollama.ResponseError):
        return None


def main():
    display_welcome()

    # Check Ollama
    available_models = list_models()
    if available_models is None:
        console.print(Panel(
            "[red]Cannot connect to Ollama.[/red]\n\n"
            "Start it with: [white]ollama serve[/white]\n"
            f"Then pull a model: [white]ollama pull {DEFAULT_MODEL}[/white]",
            title="[red]⚠ Ollama Not Running[/red]",
            border_style="red",
        ))

    model = DEFAULT_MODEL

    if available_models:
        console.print(f"[dim]Available models: {', '.join(available_models)}[/dim]")
        if DEFAULT_MODEL not in available_models:
            model = available_models[0]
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
            console.print(f"[cyan]Model set to: {escape(new_model)}[/cyan]")

        elif lower.startswith("/dir "):
            new_dir = Path(user_input[5:].strip()).expanduser().resolve()
            if new_dir.is_dir():
                agent.working_dir = new_dir
                console.print(f"[cyan]Working directory: {escape(str(new_dir))}[/cyan]")
            else:
                console.print(f"[red]Directory not found: {escape(str(new_dir))}[/red]")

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
            except Exception as e:  # noqa: BLE001 - keep the prompt alive
                console.print(f"\n[red]Error: {escape(str(e))}[/red]")
                if "--debug" in sys.argv:
                    traceback.print_exc()


if __name__ == "__main__":
    main()
