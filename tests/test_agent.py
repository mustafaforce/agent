"""Behaviour tests: a scripted model drives the real loop, parser and tools."""

import os
import time

import ollama
import pytest

import agent as void

FENCE = "```"


class Session:
    """Runs an agent task with scripted model replies and approval answers."""

    def __init__(self, root, monkeypatch):
        self.root = root
        self.approve = "y"
        self.prompts = 0
        self.agent = void.VoidAgent("test-model")
        self.agent.working_dir = root
        self._replies = iter(())
        monkeypatch.setattr(ollama, "chat", self._chat)
        monkeypatch.setattr("builtins.input", self._input)

    def _chat(self, **_):
        reply = next(self._replies, "DONE")
        if isinstance(reply, Exception):
            raise reply
        return {"message": {"content": reply}}

    def _input(self, *_):
        self.prompts += 1
        if isinstance(self.approve, BaseException):
            raise self.approve
        return self.approve

    def run(self, *replies):
        """Run one task and return the messages the agent sent after the task."""
        self._replies = iter(replies)
        self.agent.run_task("task")
        return [m["content"] for m in self.agent.messages if m["role"] == "user"][1:]


@pytest.fixture
def root(tmp_path):
    path = tmp_path / "project"
    path.mkdir()
    return path


@pytest.fixture
def session(root, monkeypatch):
    return Session(root, monkeypatch)


def write_call(path, content, fence=FENCE):
    return f"WRITE_FILE: {path}\n{fence}\n{content}{fence}"


def patch_call(path, find, replace):
    return f"PATCH_FILE: {path}\nFIND:\n{FENCE}\n{find}{FENCE}\nREPLACE:\n{FENCE}\n{replace}{FENCE}"


# ── Approval ────────────────────────────────


@pytest.mark.parametrize("answer", ["n", "", EOFError()])
@pytest.mark.parametrize(
    "call",
    [
        "RUN_SHELL: touch created",
        "RUN_CODE: script.sh",
        write_call("created", "x\n"),
        patch_call("script.sh", "touch created\n", "true\n"),
    ],
    ids=["shell", "code", "write", "patch"],
)
def test_declined_action_changes_nothing(session, root, call, answer):
    script = root / "script.sh"
    script.write_text("touch created\n")
    session.approve = answer

    result = session.run(call)[0]

    assert "declined" in result.lower()
    assert not (root / "created").exists()
    assert script.read_text() == "touch created\n"


def test_approved_shell_command_runs(session, root):
    session.run("RUN_SHELL: touch created")
    assert session.prompts == 1
    assert (root / "created").exists()


def test_read_only_tools_do_not_prompt(session, root):
    (root / "a.py").write_text("x = 1\n")
    session.run("READ_DIR: .", "READ_FILE: a.py", "SEARCH_CODE: x in .")
    assert session.prompts == 0


def test_approval_shows_change_and_escapes_control_characters(session, capsys):
    session.run(write_call("a.txt", "[/foo] \x1b[2Khidden\n"))
    out = capsys.readouterr().out
    assert "+[/foo]" in out
    assert "\\x1b[2Khidden" in out


# ── Path limits ─────────────────────────────


@pytest.mark.parametrize("path", ["../secret.py", "{outside}", "link.py"])
def test_file_tools_reject_paths_outside_working_dir(session, root, path):
    outside = root.parent / "secret.py"
    outside.write_text("SECRET = 1\n")
    (root / "link.py").symlink_to(outside)
    path = path.format(outside=outside)

    results = session.run(
        f"READ_FILE: {path}",
        write_call(path, "changed\n"),
        patch_call(path, "SECRET = 1\n", "changed\n"),
        f"RUN_CODE: {path}",
    )

    assert all("outside the working directory" in r for r in results)
    assert outside.read_text() == "SECRET = 1\n"


def test_directory_tools_do_not_follow_links_outside(session, root):
    outside = root.parent / "outside"
    outside.mkdir()
    (outside / "hidden_name.py").write_text("needle = 'secret-value'\n")
    (root / "dirlink").symlink_to(outside)
    (root / "filelink.py").symlink_to(outside / "hidden_name.py")

    results = session.run("READ_DIR: .", "SEARCH_CODE: needle in .")

    assert "hidden_name" not in results[0]
    assert "secret-value" not in results[1]


# ── Working directory ───────────────────────


def test_shell_and_relative_paths_use_working_dir(session, root):
    (root / "here.txt").write_text("found me")
    results = session.run("RUN_SHELL: cat here.txt", "READ_FILE: here.txt")
    assert all("found me" in r for r in results)


# ── Parsing ─────────────────────────────────


def test_first_tool_call_wins_over_names_inside_content(session, root):
    session.run(write_call("a.py", "READ_FILE: x\nDONE\n"))
    assert (root / "a.py").read_text() == "READ_FILE: x\nDONE\n"


def test_write_keeps_nested_code_fences(session, root):
    content = f"# Hi\n{FENCE}bash\nls\n{FENCE}\nend\n"
    session.run(write_call("R.md", content))
    assert (root / "R.md").read_text() == content


def test_longer_fence_allows_any_inner_fence(session, root):
    content = f"{FENCE}\nls\n{FENCE}\n{FENCE}bash\n"
    session.run(write_call("R.md", content, fence="````"))
    assert (root / "R.md").read_text() == content


@pytest.mark.parametrize(
    "reply",
    [
        write_call("R.md", f"a\n{FENCE}\nls\n{FENCE}\nb\n"),
        f"WRITE_FILE: R.md\n{FENCE}\ncut off",
        "WRITE_FILE: R.md\nno block",
    ],
    ids=["ambiguous", "unclosed", "missing"],
)
def test_malformed_write_is_reported_not_truncated(session, root, reply):
    result = session.run(reply)[0]
    assert "ERROR" in result
    assert not (root / "R.md").exists()


def test_second_call_in_reply_is_not_mixed_into_first(session, root):
    session.run(write_call("a", "1\n") + "\n" + write_call("b", "2\n"))
    assert (root / "a").read_text() == "1\n"
    assert not (root / "b").exists()


def test_done_in_prose_does_not_end_task(session):
    assert len(session.run("I am not DONE yet", "DONE")) == 1


@pytest.mark.parametrize("reply", ["DONE", "**DONE**", "DONE: fixed it", "Fixed.\n\nDONE\nSummary"])
def test_done_line_ends_task(session, reply):
    assert session.run(reply) == []


def test_search_pattern_may_contain_in(session, root):
    (root / "a.py").write_text("for x in items:\n")
    assert "a.py" in session.run("SEARCH_CODE: for x in items in .")[0]


# ── Patch ───────────────────────────────────


def test_blank_find_is_rejected(session, root):
    (root / "a.py").write_text("x = 1\n")
    result = session.run(patch_call("a.py", "\n", "junk\n"))[0]
    assert "ERROR" in result
    assert (root / "a.py").read_text() == "x = 1\n"


def test_patch_preserves_indentation_changes(session, root):
    (root / "a.py").write_text("if a:\n    x = 1\n")
    session.run(patch_call("a.py", "    x = 1\n", "    if b:\n        x = 1\n"))
    assert (root / "a.py").read_text() == "if a:\n    if b:\n        x = 1\n"


def test_patch_with_empty_replacement_deletes_line(session, root):
    (root / "a.py").write_text("a\nb\nc\n")
    session.run(patch_call("a.py", "b\n", ""))
    assert (root / "a.py").read_text() == "a\nc\n"


def test_patch_matches_last_line_without_newline(session, root):
    (root / "a.py").write_text("a\nb")
    session.run(patch_call("a.py", "b\n", "c\n"))
    assert (root / "a.py").read_text() == "a\nc"


def test_rapid_edits_keep_every_backup(session, root):
    (root / "a").write_text("0\n")
    session.run(write_call("a", "1\n"), write_call("a", "2\n"))
    backups = (root / ".void_backups").iterdir()
    assert sorted(b.read_text() for b in backups) == ["0\n", "1\n"]


# ── Tools ───────────────────────────────────


def test_search_works_when_project_is_under_ignored_name(session, root):
    project = root / "build" / "app"
    (project / "node_modules").mkdir(parents=True)
    (project / "a.py").write_text("needle\n")
    (project / "node_modules" / "dep.js").write_text("needle\n")
    session.agent.working_dir = project

    result = session.run("SEARCH_CODE: needle in .")[0]

    assert "a.py" in result
    assert "dep.js" not in result


def test_undecodable_file_is_reported_to_model(session, root):
    (root / "a.py").write_bytes(b"\xff\xfe")
    assert "ERROR" in session.run(patch_call("a.py", "x\n", "y\n"))[0]


def test_code_arguments_respect_quotes(session, root):
    (root / "a.sh").write_text('echo "$#:$1"\n')
    assert "1:two words" in session.run("RUN_CODE: a.sh 'two words'")[0]


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX only")
def test_timeout_stops_child_processes(session, monkeypatch):
    monkeypatch.setattr(void, "COMMAND_TIMEOUT", 0.3, raising=False)
    start = time.monotonic()
    result = session.run("RUN_SHELL: sleep 5; echo finished")[0]
    assert "timed out" in result
    assert time.monotonic() - start < 3


# ── Display and errors ──────────────────────


def test_output_with_rich_markup_is_shown_literally(session, root, capsys):
    (root / "a.py").write_text("re = '[/foo][dim]'\n")
    session.run("READ_FILE: a.py")
    assert "[/foo][dim]" in capsys.readouterr().out


def test_missing_model_suggests_pull_without_step_warning(session, capsys):
    session.run(ollama.ResponseError("model 'test-model' not found", 404))
    out = capsys.readouterr().out
    assert "ollama pull test-model" in out
    assert "max steps" not in out


def test_reply_starting_with_error_is_not_a_model_failure(session):
    assert len(session.run("ERROR handling needs work.\nRUN_SHELL: true")) == 1


def test_step_limit_is_reported(session, monkeypatch, capsys):
    monkeypatch.setattr(void, "MAX_STEPS", 2)
    session.run("hm", "hm", "hm")
    assert "max steps" in capsys.readouterr().out


# ── Startup ─────────────────────────────────


@pytest.mark.parametrize(
    ("installed", "expected"),
    [
        (["codellama:13b"], "codellama:13b"),
        (["codellama:13b", void.DEFAULT_MODEL], void.DEFAULT_MODEL),
    ],
)
def test_startup_uses_installed_model_with_tag(monkeypatch, capsys, installed, expected):
    models = [ollama.ListResponse.Model(model=name) for name in installed]
    monkeypatch.setattr(ollama, "list", lambda: ollama.ListResponse(models=models))
    monkeypatch.setattr("builtins.input", lambda *_: "exit")

    void.main()

    out = capsys.readouterr().out
    assert f"Using: {expected}" in out
    assert "Not Running" not in out


def test_startup_reports_unreachable_ollama(monkeypatch, capsys):
    def refuse():
        raise ConnectionError

    monkeypatch.setattr(ollama, "list", refuse)
    monkeypatch.setattr("builtins.input", lambda *_: "exit")
    void.main()
    assert "Not Running" in capsys.readouterr().out
