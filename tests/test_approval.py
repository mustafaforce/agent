import pytest
from calls import patch_call, write_call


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
