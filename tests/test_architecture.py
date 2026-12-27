"""Keeps imports between layers pointing inward."""

import ast
from pathlib import Path

import pytest

import void_agent

PACKAGE = Path(void_agent.__file__).parent
ALLOWED = {
    "domain": {"domain"},
    "application": {"application", "domain"},
    "infrastructure": {"infrastructure", "application", "domain"},
    "presentation": {"presentation", "application", "domain"},
}


def imported_modules(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{path}: use absolute imports"
            yield node.module


@pytest.mark.parametrize("layer", ALLOWED)
def test_layer_only_imports_inward(layer):
    files = list((PACKAGE / layer).glob("**/*.py"))
    assert files
    for path in files:
        for module in imported_modules(path):
            if module.startswith("void_agent."):
                assert module.split(".")[1] in ALLOWED[layer], f"{path.name} imports {module}"


@pytest.mark.parametrize("layer", ["domain", "application"])
def test_inner_layers_do_not_use_outside_libraries(layer):
    for path in (PACKAGE / layer).glob("**/*.py"):
        assert not {"ollama", "rich", "subprocess"} & set(imported_modules(path)), path.name
