"""What can be done with a model that doesn't make text. Each model's `does` lists the ones it can do.
The menu, and the commands' own choice of model, come from that."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from connect.catalog import makes
from connect.where import running


@dataclass(frozen=True)
class Action:
    name: str  # in `does`
    kind: str  # what it makes
    label: str  # in the menu
    question: str  # what to ask for
    needs: str = ""  # what to begin with: a picture, a recording or lyrics

    @property
    def flag(self) -> str:
        """The option that says which one."""
        return {"picture": "--from", "recording": "--like", "lyrics": "--lyrics"}[self.needs]


ACTIONS = [  # the first that a model can do is its usual one
    Action("new", "images", "Make a new one", "What should it show?"),
    Action("change", "images", "Change only what I ask", "What should change?", "picture"),
    Action("redraw", "images", "Redraw one in another style", "What should it look like?", "picture"),
    Action("new", "speech", "Read something aloud", "What should it say?"),
    Action("copy-voice", "speech", "Copy the voice in a recording", "What should it say?", "recording"),
    Action("new", "music", "Without words", "What should it sound like?"),
    Action("song", "music", "Sing lyrics that you have", "What should it sound like?", "lyrics"),
    Action("new", "video", "Make a new one", "What should happen in it?"),
    Action("animate", "video", "Bring a picture to life", "What should happen in it?", "picture"),
    Action("new", "transcripts", "Write down what's said", "", "recording"),
]
NAMES = {action.name for action in ACTIONS}


def can(catalog: dict[str, Any], model: str) -> dict[str, str]:
    """The actions a model can do, and a few words about how it does each."""
    entry = catalog["models"][model]
    about = entry.get("about", "")
    does = entry.get("does") or ["new"]
    return dict(does) if isinstance(does, dict) else dict.fromkeys(does, about)


def choose(
    catalog: dict[str, Any],
    kind: str,
    model: str | None,
    backend: str | None,
    start: Path | None = None,
    how: str | None = None,
) -> tuple[str, str | None, Action]:
    """The model asked for, or else one that's running, or else the default, that can do this: `how`, or
    the usual thing to do with a `start` if there is one. Complains before anything is rented for it."""
    beginning = next(a for a in ACTIONS if a.kind == kind and a.needs)
    thing = beginning.needs
    if start and not start.is_file():
        raise ValueError(f"there's no {thing} at {start}")
    fit = [a for a in ACTIONS if a.kind == kind and bool(a.needs) == bool(start) and how in (None, a.name)]
    # In the order of the actions, so one made for changing pictures comes before one that also can.
    able = [
        (name, action)
        for action in fit
        for name in catalog["models"]
        if makes(catalog, name) == kind and action.name in can(catalog, name)
    ]
    if model:
        if model in catalog["models"] and makes(catalog, model) == kind and model not in dict(able):
            if not start and not how:
                raise ValueError(f"{model} has to start from {_a(thing)}: add {beginning.flag} <{thing}>")
            what = how or f"start from {_a(thing)}"
            raise ValueError(f"{model} can't {what} (these can: {', '.join(dict(able)) or 'none here'})")
        action = next((action for name, action in able if name == model), fit[0] if fit else ACTIONS[0])
        return model, backend, action
    if not able:
        raise ValueError(f"no model here can do that with {kind}")
    for found, place in running(catalog, backend):
        for name, action in able:
            if name == found and action == able[0][1]:  # not a redraw when only a change was asked for
                return name, place, action
    return able[0][0], backend, able[0][1]


def _a(thing: str) -> str:
    return thing if thing == "lyrics" else f"a {thing}"
