"""`ai help`: the commands, and `ai help <command or model>` for more about one. What each model can be told
comes from its model.toml."""

from pathlib import Path
from typing import Any

from connect import lora
from connect.catalog import full_name, makes, short_name
from connect.options import describe
from connect.place import example
from connect.where import places, price

HELP = """\
ai: start any AI agent on any model, wherever the model runs.

  ai                         a menu: choose what to do from lists. Start with this

Make something:
  ai image <what>            a picture                ai speech <text>   read something aloud
  ai music <what>            music, or a song         ai video <what>    a short video
  ai transcribe <recording>  write down what's said in it
  ai opencode                a coding agent, in this folder. Any other agent works too: ai help agents

Look after models:
  ai models                  each one, where it can run, and what it costs
  ai start <model>           start one of our own, on a rented machine (it asks first) or on this computer
  ai status                  what's running, what it has cost, and its address
  ai stop                    stop it, and delete its machine
  ai train                   teach one something new, from a folder of examples
  ai backup, ai backups      keep copies, and see what has one. `ai backup --check`: what would
                             still work with only those

For more about any of these, or a model:
  ai help <command>          such as: ai help image
  ai help <model>            what it can be told, and how to get the best from it
  ai help scripts            when nobody can be asked
  ai help settings           your own, and where models and backends are listed
"""

AGENTS = """\
ai <agent> --model <name> [--on <backend>] [the agent's own arguments]

  opencode         a coding agent for the folder you're in; it can edit files and run commands
  agent            a very small one of our own, for a computer without OpenCode. It only runs commands, and
                   asks before each
  run-task         runs one task folder, with only the tools the task lists
  <any command>    gets the model as $OPENAI_BASE_URL, $OPENAI_API_KEY and $OPENAI_MODEL
  For an agent's own options: ai <agent> --help

  --model <name>   which model, by its short or full name (default: one that's running)
  --on <backend>   where to run it (default: the first that the model lists)
  --max-cost <$>   the most this session may cost, for a model that charges by the token (default: its
                   own `limit`, or $5). At that, it's stopped

  ai opencode --model kimi                             open it in this folder
  ai opencode --model kimi --continue                  carry on with the last session
  ai opencode run "explain this repo" --model glm-5    ask one thing and exit
  ai agent "install OpenCode" --model kimi
  ai run-task tasks/hello --model gpt-oss --on local --workspace ./work/hello
"""

SCRIPTS = """\
ai exec <model> --rent <dollars> -- <command>

Starts a model, runs a command, then stops the model, even if the command fails. --rent agrees to pay for a
machine, up to that much. `ai start` and `ai train` take it too.

  ai exec z-image --rent 2 -- ai image "a red fox in snow" --count 4
"""

START = """\
ai start [<model>] [--on <place>] [--hours <n>] [--rent <dollars>]

Starts a model on a rented machine (it asks first) or on this computer. It stays up until `ai stop`. A rented
one is also deleted after 30 minutes without use, or at its deadline.

  --hours <n>      the deadline (default: 4)
  --rent <$>       agree to pay beforehand, up to this much. It also sets the deadline

  ai status        what's running, what it has cost, and its address
  ai stop          stop it, and delete its machine
  ai ec2           a rented machine: give it longer, or open a shell on it. The same: ai runpod
"""

SHARED = """\
  --model <name>        which model (default: one that's running, or else the first below)
  --on <backend>        where to run it. If it isn't running there, this offers to start it
"""

FILES = f"""\
{SHARED}\
  --count <n>           make several
  --seed <n>            the same seed, prompt and model make the same one again. It's in each file's name
  --out <folder>        where to save it (default: a folder for its model, in the output folder)
  --set <name>=<value>  any other setting of the model, even one that isn't listed below
"""

LORA = """\
  --lora <name>         use one of the model's LoRAs. <name>:0.8 is a little weaker
"""

COMMANDS = {  # what it makes, and how to ask
    "image": (
        "images",
        f"""\
ai image "a red fox in snow" [options]

  --from <picture>      change only this in it: "make the jacket red". `last` is the last one made
  --how redraw          with --from, draw it again in another style instead
  --size <w>x<h>        default: 1024x1024, or the picture's shape
{LORA}{FILES}""",
    ),
    "speech": (
        "speech",
        f"""\
ai speech "Good morning." [options]

  --voice <description> "an old sailor, gruff and slow". Without it, the model picks one
  --like <recording>    copy the voice in a WAV or MP3, such as one made earlier
  --file <path>         read a text file instead
{FILES}""",
    ),
    "music": (
        "music",
        f"""\
ai music "slow jazz piano, rainy evening" [options]

  --lyrics <path>       a text file to sing. Lines like [verse] and [chorus] say what each part is
  --seconds <n>         how long
{FILES}""",
    ),
    "video": (
        "video",
        f"""\
ai video "a red fox running through snow" [options]

  --from <picture>      begin with a picture, or `last`: the last one from `ai image`
  --size <w>x<h>        default: the picture's shape, or the model's own size
  --seconds <n>         how long
  --plan <prompt>       for a model with a `writer`: use this, not one it writes
{LORA}{FILES}""",
    ),
    "transcribe": (
        "transcripts",
        f"""\
ai transcribe meeting.mp3 [options]

Prints what's said in a recording or a video: add `> meeting.txt` to save it.

  --subtitles           with when each part was said, as an .srt file has it
  --language <code>     such as en or de. Without it, the model works it out
{SHARED}""",
    ),
}

DRILL = """\
ai drill [task...] [--model <name>] [--on <backend>]    default: every task, everywhere

Runs the same checked tasks on every model and backend, and compares.

  --agent opencode      drill OpenCode instead of run-task
  --times <n>           run each task n times: models don't give the same answer every time
  --timeout <seconds>   how long one run may take (default: 600)

Without --model, it asks first if any of them cost money. It uses the tasks in tasks/ that say what they
should produce. Backends that don't answer are skipped. Exits with 1 if anything failed, or if there was
nothing to run.
"""

SETTINGS = """\
Your settings are in ~/.config/ai/config.toml:
  output = "<folder>"   where pictures, speech, music and videos are saved (now {output})

Each model has a folder in {path}/models, whose README explains it.
Backends are in config.toml beside it, plus your own in ~/.config/ai/config.toml.
Set AI_CONFIG to use another folder with those two instead.

Backends:
{backends}
"""

TEXTS = {
    **dict.fromkeys(("agents", "agent", "opencode", "run-task"), AGENTS),
    **dict.fromkeys(("scripts", "exec"), SCRIPTS),
    **dict.fromkeys(("start", "status", "stop"), START),
    "drill": DRILL,
}


def about(catalog: dict[str, Any], topic: str, path: Path, output: Path) -> str:
    if topic in COMMANDS:
        return _command(catalog, topic)
    if topic in TEXTS:
        return TEXTS[topic]
    if topic == "models":
        return models(catalog) + "\n"
    if topic == "settings":
        return SETTINGS.format(path=path, output=output, backends=_backends(catalog))
    model = full_name(catalog, topic)
    if model in catalog["models"]:
        return _model(catalog, model)
    raise ValueError(f"there's no command or model called {topic}: see `ai help` and `ai models`")


def _command(catalog: dict[str, Any], command: str) -> str:
    kind, text = COMMANDS[command]
    for name, entry in catalog["models"].items():
        if makes(catalog, name) == kind:
            text += f"\n{short_name(catalog, name)}: {entry.get('about', '')}\n{_options(entry)}"
    return f"{text}\nFor how to get the best from one: ai help <model>\n"


def _model(catalog: dict[str, Any], model: str) -> str:
    entry = catalog["models"][model]
    lines = [f"{short_name(catalog, model)}: {entry.get('about', '')}".rstrip(": ")]
    lines += [f"Its full name is {model}."] if "alias" in entry else []
    where = {place: price(catalog, model, place) for place in places(catalog, model)}
    if where:
        lines += ["", "Where:"] + [f"  {place:10} {cost or 'free'}" for place, cost in where.items()]
    if where:
        lines += ["", f"To use it: {example(catalog, model, next(iter(where)))}"]
    if options := _options(entry):
        lines += ["", "What it can be told:", options.rstrip()]
    if tips := entry.get("prompt", {}).get("tips"):
        lines += ["", "To get the best from it:", *(f"  - {tip}" for tip in tips)]
    if loras := lora.names(catalog, model):
        lines += ["", f"LoRAs, for --lora: {', '.join(loras)}"]
    if "train" in entry:
        lines += ["", f"To teach it something: ai train {short_name(catalog, model)} <name> <folder>"]
    return "\n".join(lines) + "\n"


def _options(entry: dict[str, Any]) -> str:
    """A line for each, and one for the values that it suggests."""
    names = {action: f" Only to {action}" for action in (entry.get("does") or [])}
    lines = []
    for name, option in entry.get("options", {}).items():
        only = names.get(option.get("for"), "")
        lines.append(f"  --{name:21} {describe(option)}{only}")
        if values := option.get("values"):
            lines.append(f"  {'':23} such as {', '.join(map(str, values))}")
    return "".join(f"{line.rstrip()}\n" for line in lines)


def models(catalog: dict[str, Any]) -> str:
    width = max(len(short_name(catalog, name)) for name in catalog["models"])
    lines = []
    for name, model in catalog["models"].items():
        costs = {place: price(catalog, name, place) for place in places(catalog, name)}
        found = [f"{place} ({cost})" if cost else place for place, cost in costs.items()]
        line = f"  {short_name(catalog, name):{width}} {', '.join(found)}"
        made = {
            "images": "  makes pictures",
            "speech": "  speaks",
            "music": "  makes music",
            "video": "  makes videos",
            "transcripts": "  writes down speech",
        }.get(makes(catalog, name), "")
        about = f": {model['about']}" if "about" in model else ""
        line += made + about if made else about.replace(": ", "  ", 1)
        lines.append(line.rstrip() + (f"  [{name}]" if "alias" in model else ""))
    return "\n".join(lines)


def _backends(catalog: dict[str, Any]) -> str:
    return "\n".join(f"  {name:18} {backend['base_url']}" for name, backend in catalog["backends"].items())
