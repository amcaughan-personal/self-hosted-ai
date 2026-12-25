# Instructions for agents

This is for changing the code. To use it, `ai help` and `docs/` are enough. You don't need to read all of the
code: find your change in the table below, and read those files.

**What it's for:** using any agent with any model, wherever it runs, without depending on any one company. Judge a
change by that: what would still work if a provider disappeared? Adding a model, backend or place should
take one small folder or file, and nothing else should have to know about it.

## Where things are

Everything goes through one idea, a **connection** (`connect/src/connect/catalog.py`): a URL that speaks OpenAI's
API, a key, and the model's name there. Some words mean one thing here:

- **model**: a folder in `models/`. **backend**: a URL that has models, in `config.toml`.
- **place**: a backend that `ai` can also start a model in (`local`, `ec2`, `runpod`). **storage**: where copies are kept.

| To change or add | Look at |
|---|---|
| A model | `models/README.md`, and the folder of a similar model. Usually no code |
| A model that vLLM can't run | the same, plus `servers/custom.py`. Example: `models/ace-step-1.5` |
| A company's API | `config.toml`. No code |
| A place that rents machines | `rented.py` (what they share: deadlines, costs, the connection), `ec2.py` and `runpod.py` (examples), `tunnel.py` (keeps the connection open), a line in `where.py`, a backend in `config.toml` |
| Any other place | `place.py` (what each has to do), `local.py` (an example), `where.py`, `config.toml` |
| Starting and stopping, and asking before paying | `control.py`. It's the only file that does, for every place |
| What stays connected in the background | `background.py` |
| How an agent is started | `agents.py` |
| Our own agent, for a computer without another | `small_agent.py`. It also has to work alone, on Python 3.9, so it imports nothing of ours |
| What a session may cost | `meter.py`, and `price` and `limit` under `[hosted.<backend>]` in `model.toml` |
| The menu | `menu.py` (what it asks), `picker.py` (drawing lists), `session.py` (what stays open afterwards), `progress.py` (the line that turns) |
| A new kind of thing to make | `music.py` is the smallest example. Also `actions.py`, `KINDS` in `menu.py`, `example` in `place.py`, in `__main__.py` a function and `MAKERS`, and in `help.py` `HELP`, `COMMANDS` and `models` |
| What a model can be told | `[options]` in its `model.toml`. No code. How that works: `options.py` |
| `ai help` | `help.py` |
| A LoRA | `docs/loras.md`, and `models/z-image-turbo/loras/`. No code |
| Training LoRAs | `training.py`, `[train]` in `model.toml`. No code for most models. The server they share: `servers/train` |
| How LoRAs work | `lora.py`, `servers/incoming.py` (how a server takes files), and `loras` under `[run]` in `model.toml` |
| Backups, and other places that a LoRA can be | `[storage.…]` and `[backup]` in `config.toml`, `storage.py`, `saver.py`, `servers/save.py`, `servers/storage.sh` |
| What a rented machine does | `servers/ec2-boot.sh`, then `servers/gpu.sh`. In a container, such as Runpod's: `servers/pod-boot.sh`, and `as_script` in `runpod.py`. `servers/stop-when-idle.sh` deletes it when it isn't used |
| What it's rented with | `infra/terragrunt/modules/gpu-machine` |
| Tasks, and the small agent | `tasks/`, `runner/` |

A `.py` file with no folder here is in `connect/src/connect/`. All other paths are from the top of the repo. Each file
begins with what it's for.

## Rules

- **Money:** nothing may rent a machine or use a paid model without a person agreeing. Every rented machine gets a
  deadline that the provider keeps. After testing on one, run `ai stop`, then `ai status`.
- **Private models:** a folder in `models/` whose `.gitignore` is `*` is the user's own. Never put its name
  in a commit, a pull request or a test. This repo is public.
- **Licences:** only models that anyone may use for anything, such as MIT or Apache 2.0, unless the user says otherwise.
- **Exact versions:** a model's `source` has a commit, a `FROM` has a digest, and an action has a commit.
- **Scope:** making things. Apart from `ai transcribe`, tools that only analyse, such as search or picture
  recognition, were left out on purpose.
- **Keep it simple**, in plain words. Comments say why, not what. Update `docs/`, `ai help` and this file in the
  same pull request.

## Testing

```bash
cd connect && uv sync
uv run pytest -q --ignore tests/test_ec2.py --ignore tests/test_idle.py   # quick
uv run pytest -q tests/test_ec2.py tests/test_idle.py                     # slower: run it beside the first
uv run ruff check . && uv run ruff format .
cd ../runner && uv sync && uv run pytest -q
```

They're free and offline: AWS, Docker and the models are pretend ones (`tests/aws.py`, `tests/pretend.py`). So they can't
tell whether a model really starts. For a new model or a change in `servers/`, start it once for real, which
costs money, so ask first.

To try your own copy without installing it: `AI_CONFIG=$PWD/.. uv run ai`, in `connect/`. The installed `ai`
runs the code in the folder that it was installed from.

## Surprising things

- **On Runpod there's no Docker**, so `as_script` in `runpod.py` does what a `Dockerfile` says. One that uses anything new,
  such as `ADD`, fails `tests/test_runpod.py` until that knows it.
- **AWS takes only 16 KB** for everything a machine starts with, and that includes the scripts in `servers/` and the
  model's folder. `tests/test_serving.py` checks each model.
- **The scripts in `servers/` share variables**: `gpu.sh` and `container.sh` source `storage.sh`, so a new name in one can
  clash with the others.
- **An idle machine is noticed by its `/metrics`.** A server whose numbers there don't move is deleted while it works.
  `custom.py` does this for you.
- **Changing a `Dockerfile` or anything beside it** makes that model's saved server out of date (`build` in
  `serving.py`). `model.toml` and `prompt.md` don't count.
- **A paid model without a `price`** has no limit on what it costs. Get it from AWS's price list, not from memory.
- **Bedrock lists models that this account can't use** (`403 ... not available for this account`), and only some reuse
  what they've read before. Send a real request before adding one.
- **GitHub's checks run only on pull requests into `main`**, not on one that's stacked on another.
- **Merging a change in `infra/`** starts a `terragrunt-apply` run, which waits for approval. Read its plan first.
