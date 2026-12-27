import ollama
import pytest

from void_agent.__main__ import DEFAULT_MODEL, main


@pytest.mark.parametrize(
    ("installed", "expected"),
    [
        (["codellama:13b"], "codellama:13b"),
        (["codellama:13b", DEFAULT_MODEL], DEFAULT_MODEL),
    ],
)
def test_startup_uses_installed_model_with_tag(monkeypatch, capsys, installed, expected):
    models = [ollama.ListResponse.Model(model=name) for name in installed]
    monkeypatch.setattr(ollama, "list", lambda: ollama.ListResponse(models=models))
    monkeypatch.setattr("builtins.input", lambda *_: "exit")

    main()

    out = capsys.readouterr().out
    assert f"Using: {expected}" in out
    assert "Not Running" not in out


def test_startup_reports_unreachable_ollama(monkeypatch, capsys):
    def refuse():
        raise ConnectionError

    monkeypatch.setattr(ollama, "list", refuse)
    monkeypatch.setattr("builtins.input", lambda *_: "exit")
    main()
    assert "Not Running" in capsys.readouterr().out


def test_slash_commands_reach_the_agent(monkeypatch, capsys, tmp_path):
    seen = []

    def chat(model, messages, **_):
        seen.append((model, messages[-1]["content"]))
        return {"message": {"content": "DONE"}}

    lines = iter(["/model other:1b", f"/dir {tmp_path}", "hello", "/clear", "/history", "quit"])
    monkeypatch.setattr(ollama, "list", lambda: ollama.ListResponse(models=[]))
    monkeypatch.setattr(ollama, "chat", chat)
    monkeypatch.setattr("builtins.input", lambda *_: next(lines))

    main()

    assert seen == [("other:1b", f"Working directory: {tmp_path.resolve()}\n\nTask: hello")]
    assert "0 messages, 0 steps" in capsys.readouterr().out
