# Where models run, and what they cost

A company's API, a machine that you rent, or this computer.

## Rent a machine: the short version

This also needs AWS's
[Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html),
once, and the AWS account needs what's in `infra/`. Then, from your project's folder:

```bash
ai start qwen3.8-27b
```

It says what the machine costs and asks before renting it. After 5 to 20 minutes the model is ready, and stays
ready in the background, so you can close that terminal. Then use it as often as you like:

```bash
ai opencode --model qwen3.8-27b
ai status      # what's running, and what it has cost
```

**It costs money until the machine is deleted**, and `ai` says so after each command. When you're done:

```bash
ai stop
```

It doesn't ask, because you just did. But if the model is in the middle of something, you have 10 seconds to
press `n` and keep it.

If you forget, it deletes itself after 30 minutes without use, or 4 hours at most.

You can skip `ai start`: if you use a model that isn't running, `ai` offers to start it.

## Rented machines, in more detail

`ai start <model>` rents an AWS machine with a GPU, loads the model on it, and connects this computer to it:

| Model | Machine | About |
|---|---|---|
| `gpt-oss-20b` | `g6.xlarge`, 24 GB GPU | $0.80 an hour |
| `voxcpm2` (speech), `ace-step-1.5` (music) | `g6.xlarge`, 24 GB GPU | $0.80 an hour |
| `qwen3.8-27b` | `g6e.xlarge`, 48 GB GPU | $1.86 an hour |
| `qwen4-35b` | `g6e.2xlarge`, 48 GB GPU | $2.24 an hour |
| `wan2.2-5b` (videos) | `g6e.xlarge`, 48 GB GPU | $1.86 an hour |
| `wan2.2-14b` (videos, slower and better) | `g6e.2xlarge`, 48 GB GPU, 64 GB memory | $2.24 an hour |
| `qwen-image-edit` (changes pictures) | `g6e.2xlarge`, 48 GB GPU, 64 GB memory | $2.24 an hour |
| `z-image-turbo` (pictures) | `g6e.xlarge`, 48 GB GPU | $1.86 an hour |

It takes 5 to 20 minutes to be ready. The connection stays open in the background, whichever terminals you
close. If it's lost, such as after your computer slept, the next command that uses the model connects again.

```bash
ai start <model> --hours 2     # delete it after 2 hours at most, not 4
ai ec2 extend 3                # 3 more hours, up to 12 from now
ai stop                        # delete it now
```

It can't be forgotten about. Whichever comes first deletes it:

- **The deadline** is a timer in AWS, so it works even if the machine is broken or your computer is
  off. If the timer can't be set, `ai start` deletes the machine straight away.
- **30 minutes without use**, checked by the machine itself, from when the model is ready. While it's
  still loading, it's 30 minutes without anything happening, or 90 altogether. `ai` says if it seems stuck.

It has no open ports. The connection is an AWS Session Manager tunnel, which needs an AWS session
and [its plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html).

Nothing on the machine is kept, so each one starts by fetching the model and its server: from our saved
[copies](backups.md) if they have the exact version, and otherwise from where they're published.

`servers/gpu.sh` is the part that serves the model, and knows nothing about AWS. On a machine with
its own NVIDIA GPU, `ai start --on local` runs it.

## Rent from Runpod instead

[Runpod](https://www.runpod.io) rents GPUs too, so there's a choice if AWS has none free or won't let you have one.
It needs credit in your account (enough for an hour, or it refuses), and a key:

1. Make a key at [console.runpod.io/user/credentials](https://console.runpod.io/user/credentials) that can read
   and write pods, and nothing else.
2. Put it in `~/.runpod/config.toml`, where Runpod's own command keeps it too: `apikey = "..."`. Then
   `chmod 600 ~/.runpod/config.toml`. Or set `$RUNPOD_API_KEY`.

```bash
ai start qwen3.8-27b --on runpod
```

Everything else is the same: it asks first, `ai stop` deletes it, and so do 30 minutes without use, or its deadline.
`ai runpod` is what `ai ec2` is for AWS.

| Models that need | GPU | About |
|---|---|---|
| 24 GB | L4 | $0.72 an hour |
| 48 GB | L40S, or RTX 6000 Ada if there's none | $1.12 an hour |

That's their price in December 2026, with 3 cents for the disk. If they ask for more, `ai` deletes it and says so.

Fetching the server took 7 of the 13 minutes that `qwen4-35b` needed to start there, and Runpod charges for that too.
So far only that model has been tried on Runpod for real.

What's different:

- **It's a container, not a whole machine**, so `servers/pod-boot.sh` starts the image that the model's `Dockerfile`
  begins with, and does the rest of what that says. A model whose `Dockerfile` needs more than that can't run there.
- **It doesn't use your [copies](backups.md).** It has no keys to them, so it needs the model and the image to still be
  published.
- **The deadline** is Runpod's `stopAt`. It stops the container, which then costs nothing and has nothing on it. The
  next `ai start` there removes what's left.
- **The connection** is SSH, with a key that `ai` makes for this. Only SSH's port is open.

## This computer

```bash
ai start gpt-oss-20b --on local
ai opencode --model gpt-oss-20b --on local
```

`ai stop` stops it. This needs Docker. Without a big NVIDIA GPU it's slow, and `gpt-oss-20b` is the only one here
for text that fits. With one, `ai models` shows which others can run on `local`. They also need the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).

## Backends, in more detail

- **Bedrock** needs an AWS session. `ai` turns it into a key that works only for Bedrock and lasts
  up to 12 hours (or until the session ends, if that's sooner): for a longer sitting, exit and
  start again with `ai opencode --continue --model ...`.
- **This computer** (`local`): `ai start <model> --on local`. If it has an NVIDIA GPU with enough memory for
  the model, that runs the same server as a rented machine. Otherwise it runs a compressed copy in
  [Ollama](https://ollama.com), for the models that name one. A small model can have a server of its own
  that needs no GPU, like `whisper-large-v3-turbo`. On a CPU, a small task takes seconds,
  but a coding agent takes minutes per change: it sends about 10,000 tokens of instructions before
  your question.
- **A company's API**, such as Bedrock, charges by the token. `ai models` shows the prices, and
  each session says at the end what it cost. At its limit, it's stopped: $5, or the `limit` in that model's
  `model.toml`, or `--max-cost <dollars>` for one session. That only counts what goes through `ai`, and the
  last answer can go a little over. `ai drill` asks before using every paid model.
  An agent sends the whole conversation again at each step. Kimi charges a twentieth of the price for what it
  has already read; `glm-5` and `qwen-code` charge all of it, so in a long session they aren't always cheaper. A
  new session for each task costs least.
- **A rented GPU** (`ec2`): `ai start <model> --on ec2`; see above.

If the model you ask for isn't running on `local` or `ec2`, `ai` offers to start it there. A script
is never asked, and never rents anything by accident: it has to say `--rent <dollars>`.
