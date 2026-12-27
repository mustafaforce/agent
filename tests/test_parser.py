import pytest
from calls import FENCE, write_call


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
