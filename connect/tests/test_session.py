"""What the menu opens: each request goes to the same model, and changes build on each other."""

from pathlib import Path

import pytest

from connect import session
from connect.place import Up
from connect.session import Session
from connect.where import PLACES

CATALOG = {
    "models": {
        "painter": {
            "makes": "images",
            "does": ["new", "change"],
            "options": {
                "size": {"about": "how big", "usual": "1x1", "values": ["1x1", "2x2"]},
                "steps": {},
                "strength": {"usual": 0.8, "for": "change"},
            },
            "prompt": {"tips": ["Say more"]},
        },
        "plain": {"makes": "images", "run": {"gpu_memory": 48}},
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
    assert "What should it show?  (/options for more)" in shown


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
        ["a cat", "--size=2x2", "--steps=4"],
        ["a dog", "--size=3x3", "--steps=4"],
    ]


def test_a_choice_can_be_something_else_and_is_kept_for_what_it_is_for(talk, monkeypatch):
    monkeypatch.setattr(session, "pick", lambda title, options: len(options) - 1)
    made, shown = talk(
        "/size", "3x3", "/steps", "4", "/steps", "", "/change", "b", "/strength 0.5", "c", "/new", "d"
    )
    assert made[1:] == [
        [*changed("b", "1.png"), "--size=3x3", "--steps=4"],
        [*changed("c", "2.png"), "--size=3x3", "--steps=4", "--strength=0.5"],
        ["d", "--size=3x3", "--steps=4"],
    ]
    assert "Say more" in shown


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
    made, _ = talk("/options", "make it blue", "/", "/options", "never")
    assert made == [["a fox"], changed("make it blue", "1.png")]
    assert [name for name, _ in shown[0]] == ["/again", "/change", "/size", "/steps", "/set", "/quit"]
    assert "/strength" in dict(shown[1])  # which is only for changing one
    assert dict(shown[0])["/size"] == "how big (usually 1x1)"
    assert "/undo" in dict(shown[1]) and "/new" in dict(shown[1])


def test_only_what_this_model_can_do_is_listed(talk, lists):
    talk("/", model="plain")
    assert [name for name, _ in lists[0][0]] == ["/again", "/set", "/quit"]


def test_any_setting_of_the_model_can_be_changed(talk):
    made, shown = talk("/set steps = 4", "/set", "cfg=2", "/set what", "a cat")
    assert made[1:] == [["a cat", "--steps=4", "--set", "cfg=2"]]
    assert "Write it as <name>=<value>" in shown


def test_each_one_says_what_the_machine_has_cost(talk, monkeypatch):
    monkeypatch.setattr(PLACES["ec2"], "so_far", lambda: "12 min, about $0.37")
    monkeypatch.setattr(session, "pick", lambda *_: None)
    assert talk("a cat", place="ec2")[1].count("the machine: 12 min, about $0.37") == 2
    assert "so far" not in talk("a cat")[1]


@pytest.mark.parametrize(
    ("said", "row", "stopped"),
    [
        (KeyboardInterrupt(), 0, []),
        ("/quit", 1, ["ec2"]),
        ("/quit", None, []),
        ("/stop", None, ["ec2"]),
    ],
)
def test_leaving_asks_about_the_rented_machine(talk, monkeypatch, said, row, stopped):
    asked, calls, up = [], [], [Up("painter", True, "$0.37 so far")]
    monkeypatch.setattr(PLACES["ec2"], "so_far", lambda: "$0.37 so far" if up else "")
    monkeypatch.setattr(PLACES["ec2"], "now", lambda _: up[0])
    monkeypatch.setattr(session, "pick", lambda title, options: asked.append(title) or row)
    monkeypatch.setattr(session, "stop", lambda _, place: calls.append(place) or up.clear() or 0)
    talk(said, place="ec2")
    assert asked == ([] if said == "/stop" else ["You're leaving painter:"])
    assert calls == stopped
