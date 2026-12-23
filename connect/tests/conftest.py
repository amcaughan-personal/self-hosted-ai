import pytest

from connect import __main__ as cli
from connect import actions


@pytest.fixture(autouse=True)
def nothing_is_running(monkeypatch, tmp_path):
    """So that no test asks this computer or AWS. test_where.py is about what happens when something is."""
    for module in (cli, actions):
        monkeypatch.setattr(module, "running", lambda *_: iter(()))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))  # and none sees what's really up
