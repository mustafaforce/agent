"""Builders for tool calls as a model writes them."""

FENCE = "```"


def write_call(path, content, fence=FENCE):
    return f"WRITE_FILE: {path}\n{fence}\n{content}{fence}"


def patch_call(path, find, replace):
    return f"PATCH_FILE: {path}\nFIND:\n{FENCE}\n{find}{FENCE}\nREPLACE:\n{FENCE}\n{replace}{FENCE}"
