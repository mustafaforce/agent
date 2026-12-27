import pytest
from calls import patch_call, write_call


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


def test_shell_and_relative_paths_use_working_dir(session, root):
    (root / "here.txt").write_text("found me")
    results = session.run("RUN_SHELL: cat here.txt", "READ_FILE: here.txt")
    assert all("found me" in r for r in results)
