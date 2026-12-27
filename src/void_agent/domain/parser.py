"""Parses tool calls out of model replies. The syntax is taught in application/prompt.py."""

from __future__ import annotations

import re
from itertools import dropwhile

from void_agent.domain.tool_call import ToolCall, ToolError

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


def parse_write(body: list[str]) -> str:
    """Return the file content of a WRITE_FILE call."""
    content, rest = _read_block(body)
    _reject_stray_fence(rest)
    return content


def parse_patch(body: list[str]) -> tuple[str, str]:
    """Return the (find, replace) blocks of a PATCH_FILE call."""
    find, rest = _read_block(_expect_label(body, "FIND:"))
    replace, rest = _read_block(_expect_label(rest, "REPLACE:"))
    _reject_stray_fence(rest)
    return find, replace


def parse_search(arg: str) -> tuple[str, str]:
    """Return the (pattern, directory) of a SEARCH_CODE call."""
    pattern, separator, directory = arg.rpartition(" in ")
    return (pattern.strip(), directory.strip()) if separator else (arg, ".")


def _read_block(lines: list[str]) -> tuple[str, list[str]]:
    """
    Read a fenced block at the start of lines; return (content, remaining lines).

    Inner fences with a language tag nest. An inner fence without one looks the
    same as the closing fence, so callers must check the remaining lines.
    """
    lines = _skip_blank(lines)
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


def _reject_stray_fence(lines: list[str]) -> None:
    """Refuse a block that may have been cut short by a fence inside its content."""
    for line in lines:
        if CALL_LINE.fullmatch(line):
            return
        if FENCE_LINE.fullmatch(line):
            raise ToolError(
                "The content contains ``` lines, so its end is unclear. Nothing was changed. "
                "Repeat the call with ```` (four backticks) around the content."
            )


def _skip_blank(lines: list[str]) -> list[str]:
    return list(dropwhile(lambda line: not line.strip(), lines))


def _expect_label(lines: list[str], label: str) -> list[str]:
    lines = _skip_blank(lines)
    if not lines or lines[0].strip() != label:
        raise ToolError(f"PATCH_FILE needs a {label} line followed by a ``` block.")
    return lines[1:]
