import ollama

from void_agent.application import agent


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
    monkeypatch.setattr(agent, "MAX_STEPS", 2)
    session.run("hm", "hm", "hm")
    assert "max steps" in capsys.readouterr().out
