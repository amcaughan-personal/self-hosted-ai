import pytest

from connect import __main__ as cli


@pytest.fixture(autouse=True)
def nothing_is_running(monkeypatch):
    """So that no test asks this computer or AWS. test_running.py is about what happens when something is."""
    monkeypatch.setattr(cli, "_running", lambda *_: iter(()))
