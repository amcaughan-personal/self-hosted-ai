import pytest

from connect import __main__ as cli
from connect import actions, ec2
from connect.rented import RentError


@pytest.fixture(autouse=True)
def nothing_is_running(monkeypatch, tmp_path):
    """So that no test asks this computer or AWS. test_where.py is about what happens when something is."""
    for module in (cli, actions):
        monkeypatch.setattr(module, "running", lambda *_: iter(()))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))  # and none sees what's really up

    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # nor what this user has made
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.delenv("RUNPOD_API_KEY", raising=False)

    def refuse(*_, **__):
        raise RentError("a test asked the real AWS")

    monkeypatch.setattr(ec2, "aws", refuse)
