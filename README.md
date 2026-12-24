# self-hosted-ai

Use any AI agent with any model, wherever that model runs: Amazon Bedrock, a company's API, your
own computer, or a rented GPU. Switching is one flag. The point is to use whatever is best today
without depending on any one AI company, model or machine.

## Set up, once

You need a Linux terminal (on Windows, WSL) with [git](https://git-scm.com),
[mise](https://mise.jdx.dev/getting-started.html) and the
[AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html).
Paste these in, one line at a time:

```bash
git clone https://github.com/amcaughan-personal/self-hosted-ai ~/repos/self-hosted-ai
cd ~/repos/self-hosted-ai
mise install                              # the tools this uses
mise use -g aqua:anomalyco/opencode@2.5.1 # OpenCode, the coding agent, in every folder
mise exec -- uv tool install --editable ./connect    # the `ai` command
mise exec -- uv tool install --editable ./runner     # the small agent that `ai drill` uses
```

Check it worked: `ai models` should print a list. If it says "command not found", close the
terminal and open a new one.

## Start

```bash
ai
```

That opens a [menu](docs/menu.md), where you choose what to do from lists. It shows what each model
costs, and asks before renting a machine. Or say it in one line:

```bash
ai opencode --model kimi              # a coding agent, in this folder. Sign in first: aws sso login
ai image "a red fox in snow"          # a picture. It offers to rent a machine, for $1.86 an hour
ai status                             # what's running, and what it has cost
ai stop                               # stop it, and stop paying
```

A rented machine costs money until it's deleted. If you forget, it deletes itself after 30 minutes without use, or 4
hours at most.

## Read more

| To | Read |
|---|---|
| find your way around the menu | [The menu](docs/menu.md) |
| write code with an agent, or use a model from a script or another program | [Coding agents, and other programs](docs/agents.md) |
| make pictures, speech, music or videos, or write down a recording | [Pictures, speech, music and videos](docs/making-things.md) |
| use a LoRA, or train one from your own pictures | [LoRAs](docs/loras.md) |
| know where models run, what they cost, and what stops them | [Where models run](docs/running-models.md) |
| keep copies, in case a model disappears | [Backups](docs/backups.md) |
| add a model, a company or a place to rent from | [Adding things](docs/adding-things.md) |
| run small jobs, or compare models | [Tasks and the drill](docs/tasks.md) |
| understand how it's built | [How it works](docs/how-it-works.md) |

`ai help` lists every command. To change the code, start with [AGENTS.md](AGENTS.md).

## If something goes wrong

| What you see | What to do |
|---|---|
| `Unable to locate credentials`, or an expired token | Sign in to AWS again: `aws sso login` |
| `command not found: ai` | Open a new terminal. If it still happens, repeat the setup |
| `nothing answers at http://localhost:8000` | The model isn't running or isn't ready: `ai status` |
| You're not sure whether you're paying for a machine | `ai status` |
| `AWS has no free ... right now` | Try again later, or another model |
