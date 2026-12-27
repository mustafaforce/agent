"""Tools that read, search and change files in a workspace."""

from __future__ import annotations

import difflib
import os
import shutil
from datetime import datetime
from itertools import islice
from pathlib import Path
from typing import Callable

from void_agent.domain.tool_call import ToolError
from void_agent.infrastructure.workspace import Workspace

MAX_FILE_SIZE_KB = 100  # larger files are only read in part
BACKUP_DIR = ".void_backups"

IGNORED_DIRS  = {".git", "node_modules", "__pycache__", ".venv", "venv",
                 "dist", "build", ".next", ".nuxt", "coverage", BACKUP_DIR}
IGNORED_FILES = {".DS_Store", "package-lock.json", "yarn.lock"}

CODE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".c", ".cpp", ".go",
    ".rs", ".rb", ".php", ".cs", ".swift", ".kt", ".r", ".sh", ".bash",
    ".html", ".css", ".scss", ".json", ".yaml", ".yml", ".toml", ".md"
}


class FileTools:
    def __init__(self, workspace: Workspace, approve: Callable[[str, str], None]):
        self._workspace = workspace
        self._approve = approve  # raises ToolError if the user declines

    def read_dir(self, path: str) -> str:
        """Recursively list directory contents with sizes."""
        root = self._workspace.resolve_dir(path)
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
        p = self._workspace.resolve_file(path)
        size_kb = p.stat().st_size / 1024
        with p.open(encoding="utf-8", errors="replace") as f:
            if size_kb > MAX_FILE_SIZE_KB:
                head = "".join(islice(f, 200))
                return f"WARNING: File is large ({size_kb:.0f}KB). First 200 lines only.\n\n{head}"
            numbered = [f"{i:4d} │ {line}" for i, line in enumerate(f, 1)]
        return f"File: {p} ({len(numbered)} lines)\n\n{''.join(numbered)}"

    def write_file(self, path: str, content: str) -> str:
        """Write content to a file, creating a backup first."""
        p = self._workspace.resolve(path)
        original = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        self._save(p, original, content)
        return f"✓ Written: {p} ({len(content.splitlines())} lines)"

    def patch_file(self, path: str, find: str, replace: str) -> str:
        """Replace the first occurrence of find in a file."""
        p = self._workspace.resolve_file(path)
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
        name = str(p.relative_to(self._workspace.root))
        diff = list(difflib.unified_diff(
            original.splitlines(), content.splitlines(), name, name, lineterm=""
        ))
        self._approve(f"Write {name}", "\n".join(diff) or "(no line changes)")

        if p.exists():
            backup_dir = p.parent / BACKUP_DIR
            backup_dir.mkdir(exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            shutil.copy2(p, backup_dir / f"{p.name}.{timestamp}.bak")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

        changes = [line[0] for line in diff[2:]]  # skip the ---/+++ header
        return changes.count("+"), changes.count("-")

    def search_code(self, pattern: str, directory: str) -> str:
        """Search code files for text, ignoring case."""
        root = self._workspace.resolve_dir(directory)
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
