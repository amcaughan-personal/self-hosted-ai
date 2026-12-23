"""What the menu opens: each request goes to the same model, and changes build on each other."""

from pathlib import Path

import pytest

from connect import session
from connect.session import Session
from connect.where import PLACES

CATALOG = {
    "models": {
        "painter": {
            "makes": "images",
            "does": ["new", "change"],
            "choices": {"size": ["1x1", "2x2"], "steps": [4, 9]},
            "settings": {"size": "1x1"},
        },
        "plain": {"makes": "images", "serve": {"gpu_memory": 48}},
    }
}


@pytest.fixture
def talk(monkeypatch, capsys):
    """Says these to a session. Gives the arguments of each thing it made, and what it showed."""
    monkeypatch.setattr(PLACES["ec2"], "so_far", lambda: "")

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
    assert "What should it show?  (/ to do something else)" in shown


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


@pytest.fixture
def lists(monkeypatch):
    """Chooses these rows from the lists that open, and gives what each list had."""
    shown, choices = [], []

    def pick(title, options):
        names = [option if isinstance(option, str) else option[0] for option in options]
        shown.append(options)
        return names.index(choices.pop(0)) if choices else None

    monkeypatch.setattr(session, "pick", pick)
    return shown, choices


def test_a_slash_lists_what_else_can_be_done(talk, lists):
    shown, choices = lists
    choices += ["/change", "/undo", "/quit"]
    made, _ = talk("/", "make it blue", "/", "/", "never")
    assert made == [["a fox"], changed("make it blue", "1.png")]
    assert [name for name, _ in shown[0]] == ["/again", "/change", "/size", "/steps", "/model", "/quit"]
    assert dict(shown[0])["/size"] == "Choose the size, now 1x1"
    assert "/undo" in dict(shown[1]) and "/new" in dict(shown[1])


def test_only_what_this_model_can_do_is_listed(talk, lists):
    talk("/", model="plain")
    assert [name for name, _ in lists[0][0]] == ["/again", "/model", "/quit"]


def test_a_model_that_does_something_else_asks_for_that(talk, monkeypatch):
    became = []
    changer = {"makes": "images", "does": ["change"]}
    monkeypatch.setitem(CATALOG["models"], "changer", changer)
    monkeypatch.setattr(session, "which_model", lambda *_: ("changer", "cloud"))
    monkeypatch.setattr(session, "_become", became.append)
    _, shown = talk("/model", "make it blue", model="plain")
    assert "changer does something else: change only what i ask" in shown
    command = ["session", "image", *changed("make it blue", "1.png")]
    assert became == [[*command, "--model", "changer", "--on", "cloud"]]


def test_each_one_says_what_the_machine_has_cost(talk, monkeypatch):
    monkeypatch.setattr(PLACES["ec2"], "so_far", lambda: "12 min, about $0.37")
    monkeypatch.setattr(session, "pick", lambda *_: None)
    assert talk("a cat", place="ec2")[1].count("the machine so far: 12 min, about $0.37") == 2
    assert "so far" not in talk("a cat")[1]


@pytest.mark.parametrize(("row", "deleted"), [(0, []), (1, [["down"]]), (None, [])])
def test_leaving_asks_about_the_rented_machine(talk, monkeypatch, row, deleted):
    asked = []
    monkeypatch.setattr(PLACES["ec2"], "so_far", lambda: "12 min, about $0.37")
    monkeypatch.setattr(session, "pick", lambda title, options: asked.append(title) or row)
    calls = []
    monkeypatch.setattr(PLACES["ec2"], "main", lambda _, arguments: calls.append(arguments))
    talk(KeyboardInterrupt(), place="ec2")
    assert "12 min, about $0.37" in asked[0]
    assert calls == deleted


def test_switching_replaces_the_rented_machine_once_the_user_agrees(talk, monkeypatch):
    calls, became, rows = [], [], [1, 0]
    monkeypatch.setattr(session, "which_model", lambda _, models: (next(iter(models)), "ec2"))
    monkeypatch.setattr(PLACES["ec2"], "price", lambda *_: "$1 an hour")
    monkeypatch.setattr(session, "pick", lambda title, options: rows.pop(0))
    monkeypatch.setattr(PLACES["ec2"], "main", lambda _, arguments: calls.append(arguments) or 0)
    monkeypatch.setattr(session, "_become", became.append)
    talk("/model", place="ec2")
    assert (calls, became) == ([], [])  # they chose to stay
    talk("/model", place="ec2")
    assert calls == [["down"]]
    assert became == [["ec2", "up", "plain", "--", "session", "image", "a fox"]]


def test_switching_keeps_the_picture_that_the_last_request_began_with(talk, monkeypatch):
    became = []
    monkeypatch.setitem(CATALOG["models"], "other", CATALOG["models"]["painter"])
    monkeypatch.setattr(session, "which_model", lambda *_: ("other", "home"))
    monkeypatch.setattr(session, "_become", became.append)
    talk("add a dog", "/model", how="change", start=Path("mine.png"))
    expected = ["session", "image", "add a dog", "--from", "1.png", "--how", "change"]
    assert became == [[*expected, "--model", "other", "--on", "home"]]


def test_switching_needs_another_model(talk, monkeypatch):
    monkeypatch.delitem(CATALOG["models"], "plain")
    assert "There's no other model for images" in talk("/model")[1]
