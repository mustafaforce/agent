import os
import time

import pytest

from void_agent.infrastructure import command_tools


def test_code_arguments_respect_quotes(session, root):
    (root / "a.sh").write_text('echo "$#:$1"\n')
    assert "1:two words" in session.run("RUN_CODE: a.sh 'two words'")[0]


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX only")
def test_timeout_stops_child_processes(session, monkeypatch):
    monkeypatch.setattr(command_tools, "COMMAND_TIMEOUT", 0.3)
    start = time.monotonic()
    result = session.run("RUN_SHELL: sleep 5; echo finished")[0]
    assert "timed out" in result
    assert time.monotonic() - start < 3
