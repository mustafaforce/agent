"""Keeps file access inside one directory."""

from __future__ import annotations

from pathlib import Path

from void_agent.domain.tool_call import ToolError


class Workspace:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def resolve(self, path: str) -> Path:
        """Resolve a path, following links, and require it to be inside the root."""
        resolved = (self.root / Path(path).expanduser()).resolve()
        if not resolved.is_relative_to(self.root):
            raise ToolError(f"{path} is outside the working directory {self.root}")
        return resolved

    def resolve_file(self, path: str) -> Path:
        p = self.resolve(path)
        if not p.is_file():
            raise ToolError(f"File not found: {path}")
        return p

    def resolve_dir(self, path: str) -> Path:
        p = self.resolve(path)
        if not p.is_dir():
            raise ToolError(f"Directory not found: {path}")
        return p
