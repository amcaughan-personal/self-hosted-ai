import pytest

from connect import __main__ as cli
from connect import actions, menu


@pytest.fixture(autouse=True)
def nothing_is_running(monkeypatch):
    """So that no test asks this computer or AWS. test_running.py is about what happens when something is."""
    for module in (cli, actions, menu):
        monkeypatch.setattr(module, "running", lambda *_: iter(()))
