"""What the menu opens: each request goes to the same model, and changes build on each other."""

from pathlib import Path

import pytest

from connect import session
from connect.session import Session

CATALOG = {
    "models": {
        "painter": {
            "makes": "images",
            "does": ["new", "change"],
            "choices": {"size": ["1x1", "2x2"], "steps": [4, 9]},
        },
        "plain": {"makes": "images"},
    }
}


@pytest.fixture
def talk(monkeypatch, capsys):
    """Says these to a session. Gives the arguments of each thing it made, and what it showed."""
    monkeypatch.setattr(session.ec2, "so_far", lambda: "")

    def run(*said, model="painter", place="home", how="new", start=None, prompt="a fox", fail=()):
        made, lines = [], iter(said)

        def make(arguments):
            made.append(arguments)
            if len(made) in fail:
                raise RuntimeError("out of memory")
            return [Path(f"{len(made)}.png")]

        def answer(_):
            line = next(lines, EOFError())
            if isinstance(line, BaseException):
                raise line
            return line

        monkeypatch.setattr("builtins.input", answer)
        Session(CATALOG, "images", model, place, Path("out"), make, how, start, prompt).run()
        return made, capsys.readouterr().err

    return run


def changed(prompt, start):
    return [prompt, "--from", start, "--how", "change"]


def test_it_makes_one_then_waits_for_more(talk):
    made, shown = talk("a cat", "", "/again", "/quit", "never")
    assert made == [["a fox"], ["a cat"], ["a cat"]]
    assert "/again  /change  /size  /steps  /quit" in shown


def test_changes_build_on_each_other_and_can_be_undone(talk):
    made, _ = talk("/change make it blue", "add a dog", "/undo", "add a cat", "/again", "/new", "a car")
    assert made == [
        ["a fox"],
        changed("make it blue", "1.png"),
        changed("add a dog", "2.png"),
        changed("add a cat", "2.png"),
        changed("add a cat", "2.png"),
        ["a car"],
    ]


def test_choices_stay_until_they_are_changed(talk, monkeypatch):
    monkeypatch.setattr(session, "pick", lambda title, options: options.index("2x2"))
    made, _ = talk("/size", "/steps 4", "a cat", "/size 3x3", "a dog")
    assert made[1:] == [
        ["a cat", "--size", "2x2", "--set", "steps=4"],
        ["a dog", "--size", "3x3", "--set", "steps=4"],
    ]


def test_a_failure_doesnt_end_it_or_count_as_a_change(talk):
    start = Path("mine.png")
    made, shown = talk("add a dog", "add a cat", how="change", start=start, fail=[2])
    assert [arguments[2] for arguments in made] == ["mine.png", "1.png", "1.png"]
    assert "out of memory" in shown


def test_only_what_the_model_can_do_is_offered(talk):
    made, shown = talk("/change it", "/size 2x2", model="plain")
    assert made == [["a fox"]]
    assert "Or: /again  /quit" in shown


@pytest.mark.parametrize(("row", "deleted"), [(0, []), (1, [["down"]]), (None, [])])
def test_leaving_asks_about_the_rented_machine(talk, monkeypatch, row, deleted):
    asked = []
    monkeypatch.setattr(session.ec2, "so_far", lambda: "12 min, about $0.37")
    monkeypatch.setattr(session, "pick", lambda title, options: asked.append(title) or row)
    calls = []
    monkeypatch.setattr(session.ec2, "main", lambda _, arguments: calls.append(arguments))
    talk(KeyboardInterrupt(), place="ec2")
    assert "12 min, about $0.37" in asked[0]
    assert calls == deleted
