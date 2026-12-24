"""A small agent, for a computer that has no other one yet: `ai agent`. It can do one thing, run a command,
and a person agrees to each. That's enough to install a better one, or to repair something.

It needs only Python (3.9 or newer), so this file also works by itself, copied anywhere:

    OPENAI_BASE_URL=... OPENAI_API_KEY=... OPENAI_MODEL=... python3 small_agent.py "install OpenCode"
"""

import json
import os
import platform
import subprocess
import sys
import urllib.error
import urllib.request

NEEDS = ("OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL")
MOST = 20_000  # characters of a command's output that the model gets, so that a long one doesn't fill it up
RULES = """You help a person at their computer, by running commands in its shell. The person sees each command
and has to agree to it, so run one small step at a time, and say in a few words what it's for. Look before you
change anything. Each command starts in the same folder, and you can't type into it. To write a file, use a
command too. When you're done, check that it worked, and say so briefly."""
RUN = {
    "type": "function",
    "function": {
        "name": "run",
        "description": "Run a shell command. Gives its output and exit code.",
        "parameters": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
    },
}


def main():
    if {"-h", "--help"} & set(sys.argv[1:]):
        return print(__doc__)
    if missing := [name for name in NEEDS if not os.environ.get(name)]:
        sys.exit(f"not set: {', '.join(missing)}. With ai: ai agent --model <name>")
    about = f"It runs {platform.system()} ({platform.machine()}). The folder is {os.getcwd()}."
    messages = [{"role": "system", "content": f"{RULES}\n{about}"}]
    print("A small agent. It asks before each command. To leave: Ctrl-D")
    wanted = " ".join(sys.argv[1:])
    while True:
        try:
            wanted = wanted or input("\nWhat should it do? ").strip()
        except (EOFError, KeyboardInterrupt) as _:
            return print()
        if wanted:
            messages.append({"role": "user", "content": wanted})
            try:
                work(messages)
            except KeyboardInterrupt:
                print("\nStopped.")
            except (OSError, ValueError, LookupError) as error:
                print(f"\nThe model didn't answer: {error}")
        wanted = ""


def work(messages):
    """Until the model has nothing more to run."""
    while True:
        print("...", flush=True)
        answer = ask(messages)
        # Its own thoughts too: some models lose track without them.
        kept = {name: answer[name] for name in ("tool_calls", "reasoning") if answer.get(name)}
        messages.append({"role": "assistant", "content": answer.get("content") or "", **kept})
        if answer.get("content"):
            print(plain(answer["content"].strip()))
        if not answer.get("tool_calls"):
            return
        for call in answer["tool_calls"]:
            result = run(call["function"]["arguments"])
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})


def ask(messages):
    asked = {"model": os.environ["OPENAI_MODEL"], "messages": messages, "tools": [RUN]}
    headers = {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}", "Content-Type": "application/json"}
    url = os.environ["OPENAI_BASE_URL"].rstrip("/") + "/chat/completions"
    request = urllib.request.Request(url, json.dumps(asked).encode(), headers)
    try:
        with urllib.request.urlopen(request, timeout=3600) as answer:  # a slow computer can take long
            return json.load(answer)["choices"][0]["message"]
    except urllib.error.HTTPError as error:
        raise ValueError(f"{error.code}: {error.read(2000).decode(errors='replace')}") from None


def run(arguments):
    """What the model is told about it, whatever happens: each call has to have an answer."""
    try:
        command = json.loads(arguments)["command"]
        print(f"\n    {plain(command)}\n".replace("\n", "\n    ").rstrip())
    except (ValueError, LookupError, TypeError, AttributeError) as error:
        return f"that isn't a command: {error!r}"
    try:
        said = input("\nRun it? y, or say what to do instead: ").strip()
    except (EOFError, KeyboardInterrupt) as _:
        said = ""
    if said.lower() not in ("y", "yes"):
        return f"The person didn't agree to run it. They said: {said or 'nothing. Ask what they want'}"
    # Without the key, which no command needs.
    env = {name: value for name, value in os.environ.items() if name != "OPENAI_API_KEY"}
    output = ""
    with subprocess.Popen(
        command,
        shell=True,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    ) as process:
        try:
            for line in process.stdout:
                print(line, end="", flush=True)
                output += line
        except KeyboardInterrupt:  # it's for the command, which got it too
            output += "\n(stopped by the person)"
    if len(output) > MOST:
        output = f"{output[: MOST // 2]}\n(... left out ...)\n{output[-MOST // 2 :]}"
    return f"{output}\nexit code {process.returncode}"


def plain(text):
    """With nothing in it that a terminal would obey, or a command could look like another one."""
    return "".join(c if c.isprintable() or c in "\n\t" else f"\\x{ord(c):02x}" for c in text)


if __name__ == "__main__":
    main()
