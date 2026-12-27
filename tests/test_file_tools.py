from calls import patch_call, write_call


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


def test_search_works_when_project_is_under_ignored_name(session, root):
    project = root / "build" / "app"
    (project / "node_modules").mkdir(parents=True)
    (project / "a.py").write_text("needle\n")
    (project / "node_modules" / "dep.js").write_text("needle\n")
    session.change_dir(project)

    result = session.run("SEARCH_CODE: needle in .")[0]

    assert "a.py" in result
    assert "dep.js" not in result


def test_undecodable_file_is_reported_to_model(session, root):
    (root / "a.py").write_bytes(b"\xff\xfe")
    assert "ERROR" in session.run(patch_call("a.py", "x\n", "y\n"))[0]
