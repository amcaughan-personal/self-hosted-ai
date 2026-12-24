# self-hosted-ai

Use any AI agent with any model, wherever that model runs: Amazon Bedrock, a company's API, your
own computer, or a rented GPU. Switching is one flag. The point is to use whatever is best today
without depending on any one AI company, model or machine.

## Start here

### Set up, once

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

Then type `ai`, [explained next](#choose-from-a-menu).

### Choose from a menu

```bash
ai
```

This is the easiest way in: you don't need to know any names or commands. The arrow keys move, Enter chooses,
Esc goes back and `q` leaves. It begins with what's running, and what that has cost:

```
z-image is up: $0.42 so far ($1.86 an hour)

> Continue with z-image
  Make something else             picture, speech, music, video
  Chat or code, in this folder    ai opencode
  Stop z-image                    ai stop
  Check backups                   ai backups
  Help                            ai help
```

The first choice never costs or deletes anything by itself. The words on the right are the same thing as a command.

**To code or chat**, go to your project's folder first, and choose that. Then choose a model:

```
Which model?

  glm-5       bedrock        $1.00 in, $3.20 out/mil   ready now      big; cheaper than kimi for short tasks
> kimi        bedrock        $4.40 in, $22.00 out/mil  ready now      the most capable
  gpt-oss     this computer                            free, slow     small and weak: for testing
  qwen-big    rented (AWS)   $2.24 an hour             5-20 min wait  the best at code of those we run ourselves
```

Each row is a model in one place, so one that runs in two has two rows. Then comes what it costs, and how soon
it's ready. `/mil` is per million tokens, and a session of those stops at a limit. A rented machine is paid for
by the hour, and it asks before renting one. In a narrow window, what doesn't fit is shown under the list for the
row you're on. OpenCode then opens in this folder.

**To make a picture**, choose *Make something*, *Picture*, then `z-image`. When it's ready, say what you want:

```
• What should it show?  (/options for more)
> a red fox in snow
```

It saves the picture in `~/ai-output`, says where, how long it took and what the rented machine has cost so far.
Then it asks for the next one. `/options` lists what else this model can do, such as:

```
  /again    Make the last one again, a little different
  /redraw   Redraw one in another style
  /size     Choose the size
  /lora     Use a LoRA
  /set      Any other setting of the model, as <name>=<value>
  /quit     Leave, and choose whether to stop the model
```

You can also type those, with what you want: `/redraw an oil painting`. From there, each request starts from the
last result, and `/undo` goes back one. `/stop` leaves and stops the model at once.

**To copy a voice, sing your lyrics, or start from a picture you have**, choose that in `/options`. It offers the
last ones you made, or you can type where a file is, such as `~/Music/me.wav`. In Windows,
`C:\Users\me\photo.png` is `/mnt/c/Users/me/photo.png` here.

**To change to another model**, make something else with it. Only one can be up at a time, so it asks before
replacing the one you have.

### Use a coding agent

Go to the folder of a project you want help with, sign in to AWS (`aws sso login`), then:

```bash
ai opencode --model kimi-k3.1
```

Type what you want in plain English and press Enter. To leave, press Ctrl-C. This one runs on
Amazon Bedrock: nothing to start or stop, and you pay for what
it reads and writes ([prices](https://aws.amazon.com/bedrock/pricing/)). `ai` stops
a session that reaches $5; `--max-cost 1` changes that for one session. The account's budget, in
personal-infra, sends an email at $30 and $50 a month.

### Use your own rented GPU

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

### Use this computer

```bash
ai start gpt-oss-20b --on local
ai opencode --model gpt-oss-20b --on local
```

`ai stop` stops it. This needs Docker. Without a big NVIDIA GPU it's slow, and `gpt-oss-20b` is the only one here
for text that fits. With one, `ai models` shows which others can run on `local`. They also need the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).

### Make pictures

Start the model once:

```bash
ai start z-image
```

When it says it's ready, ask for as many as you like. Each takes a few seconds, and is saved in a folder for its model, in `~/ai-output`:

```bash
ai image "a red fox in snow"
ai image "a red fox asleep in snow" --count 4
ai image "a red fox in snow" --seed 7 --set num_inference_steps=20
```

Without `--model`, it goes to the picture model that's running, or else the usual one. Speech and video
work the same way. An agent uses the text model that's running, if there is one, but has no usual one.

A model's usual settings are in `models/<name>/model.toml`; `--set` changes one for that picture. Each file also
holds its prompt, model, seed, size and settings, so you can make it again.

To save them somewhere else every time, put this in `~/.config/ai/config.toml`. For just one, add
`--out <folder>`.

```toml
output = "~/Pictures/ai"
```

When you're finished, `ai stop`.

To change a picture you have, say what should be different:

```bash
ai image "make the jacket red" --from me.png
ai image "an oil painting of a harbour" --from photo.jpg --how redraw --set strength=0.8
```

`--from last` is the last picture you made. The first changes only what you ask, with `qwen-image-edit`. That
needs a bigger machine, so if another model is up, it asks before replacing it. The second draws the whole
picture again with `z-image-turbo`, keeping the rough layout: a higher `strength`, up to 1, keeps less, and
0.6 barely changes it.

### Use a LoRA

A LoRA is a small file that teaches a model something new, such as a way of drawing. It works only with the
model it was made for, and so far only `z-image-turbo` can use them.

```bash
ai image "a lighthouse in a storm" --lora pixel-art
ai image "a lighthouse in a storm" --lora pixel-art:0.7   # a little weaker
```

In a session from the menu, `/lora` picks one, and it's used until you change it. Nothing is fetched before
that. Each is a small file in its model's folder, such as
`models/z-image-turbo/loras/pixel-art/lora.toml`:

```toml
source = "tarn59/pixel_art_style_lora_z_image_turbo@0a5092d1619664d94a5a36784f92db84b3ae62bd"
begin = "Pixel art style."   # if its maker says that prompts have to start with something
```

It comes from one of your [storages](#backups) if `ai backup z-image/pixel-art --to s3` has put it there, and
otherwise from Hugging Face, always in that exact version. `source` can also be a file on this computer. Most
LoRAs made with [ai-toolkit](https://github.com/ostris/ai-toolkit) work. For another kind, `ai` says that it
can't use it. Check the licence of each one you add. To keep one to yourself, hide it from git as you would a
model: `echo '*' > models/<model>/loras/<name>/.gitignore`.

### Train a LoRA

To teach `z-image` something new yourself, such as a way of drawing:

1. Put 15 to 30 pictures of it in a folder. Varied ones work better than many that are alike.
2. Beside each, write a sentence about what's in it: `03.txt` for `03.jpg`. Leave out the thing that you're
   teaching. For a way of drawing, that's "a cat on a roof", not "a cat on a roof in ink".
3. Train it:

```bash
ai train z-image ink ~/pictures/ink
ai image "a lighthouse in a storm" --lora ink
```

It asks before renting a machine, takes about an hour, and deletes the machine at the end. That costs about $2.
You can close the terminal: the same command comes back to it. But do that soon, because the machine is
deleted 30 minutes after it's done, and what wasn't fetched by then is lost.

Everything goes in `~/ai-output/z-image-turbo/loras/ink/`, so it never reaches git. As it learns, it makes the
same few pictures every 500 steps, and `compare.jpg` there shows them all. Too few steps change little, and
too many only copy your pictures. It uses the last step. If an earlier one looks better, change `source` in
`lora.toml` there. `ai train --help` has more options, such as your own test pictures.

Only use pictures that you may use, and don't teach it a person who hasn't agreed.

### Make speech

```bash
ai speech "Good morning. The kettle is on."
ai speech "All hands on deck!" --voice "an old sailor, gruff and slow"
ai speech --file story.txt --like ~/ai-output/voxcpm2/all-hands-on-deck-7.wav
```

It offers to rent a machine if one isn't running. `--voice` describes a voice, and gives a slightly
different one each time. When you like one, keep using it by giving its file to `--like`. The files
go in `~/ai-output` and hold what made them, as with pictures.

### Make music

```bash
ai music "slow jazz piano with brushed drums, a rainy evening"
ai music "upbeat synthwave, female voice" --lyrics song.txt --seconds 120
```

Name the style, instruments, mood and voice. Lyrics go in a text file, where lines like `[verse]` and `[chorus]`
say what each part is. Without them, it's an instrumental.

### Make videos

```bash
ai video "a red fox running through deep snow, seen from the side"
ai video "the fox looks up and trots away" --from ~/ai-output/z-image-turbo/a-red-fox-in-snow-7.png
ai video "a lighthouse in a storm" --size 704x1280 --seconds 3
```

They're up to 5 seconds long, without sound. These use `wan2.2-5b`, which takes about 5 minutes for each.
`--model wan2.2-14b` is better but takes most of an hour (about $1.75), and can't start from a picture. With
`--from`, the video takes the picture's shape. A shorter or smaller one is quicker, so it's a cheap way to try an idea. Say what
moves, and how the camera moves, not only what's there.

Some video models only understand a detailed scene plan. Give one a `prompt.writer` in its `model.toml`, and that text
model turns your sentence into the plan first.

### Write down what's said

```bash
ai transcribe meeting.mp3 > meeting.txt
ai transcribe holiday.mp4 --subtitles > holiday.srt
```

This runs on this computer, without a GPU: nothing is sent anywhere or rented. It offers to start the
model, which takes a few minutes the first time. After that, it takes about half as long as the recording
plays, and at least 20 seconds. `--language en` saves it working out the language. Only one model runs on
this computer at a time, so starting this stops another one. `ai stop` stops it.

### Use a model from another program

Once a model is up, `ai start` and `ai status` show its address and name, to give any program that can use
OpenAI's API.

[ComfyUI](https://docs.comfy.org/installation/system_requirements) is one. Copy
[vLLM-Omni's nodes](https://github.com/vllm-project/vllm-omni/tree/v0.34.0/apps/ComfyUI-vLLM-Omni) into its
`custom_nodes` folder and start it with `python main.py --cpu`: the rented machine does the work, so yours needs no
GPU. Open an example under *Templates*, *vLLM-Omni*, and give its node that address and model.

### Use it in a script

Nobody is there to be asked, so a script never rents anything unless it's told how much it may spend:

```bash
ai exec z-image --rent 2 -- ai image "a red fox in snow" --count 4
```

This starts the model, runs the command after `--`, and then stops the model, even if the command failed. (With
`ai start ... && ai image ... && ai stop`, a failure would leave the machine running.) `--rent 2` agrees to pay
up to $2, and sets the machine's deadline to match. If the model was already up, it's used and left up. For more
than one command, use a script: `-- ./my-script.sh`.

### If something goes wrong

| What you see | What to do |
|---|---|
| `Unable to locate credentials`, or an expired token | Sign in to AWS again: `aws sso login` |
| `command not found: ai` | Open a new terminal. If it still happens, repeat the setup |
| `nothing answers at http://localhost:8000` | The model isn't running or isn't ready: `ai status` |
| You're not sure whether you're paying for a machine | `ai status` |
| `AWS has no free ... right now` | Try again later, or another model |

`ai help` lists everything else. The rest of this page explains how it works.

## How it fits together

Each part knows only the contract with the next, so any of them can be replaced:

```
 AGENT                    CONNECTION                    BACKEND                  PLACE
 opencode, run-task,  ──  URL, key, model name    ──►   anything that speaks ──  AWS, a company's API,
 any command              (`ai` makes it from           the OpenAI chat API      this computer, a GPU
                          models/ and config.toml)
```

- **Agents** get the connection as `OPENAI_BASE_URL`, `OPENAI_API_KEY` and `OPENAI_MODEL`. Any
  command works: `ai <command> --model <name>`. One with its own configuration format (OpenCode)
  has a small adapter in `connect/src/connect/agents.py`, the only place that knows the format.
- **`models/<name>/`** is everything about one model. `model.toml` says what each company that hosts it calls
  it and, for one we can run ourselves, where it comes from and the GPU it needs. Its `Dockerfile` is the
  server for it: the version, options, and anything else it needs. The machine that runs the model builds it.
- **`config.toml`** says which backends exist. Agents and tasks never name one.
- **A backend** is any server that speaks the OpenAI chat API, the one protocol nearly everything
  offers: Bedrock, most companies' APIs, Ollama, vLLM. (For pictures, speech, music, video and transcripts, it's
  OpenAI's APIs for those.)
  There is no gateway in between to run or secure.
- **What builds up over time is plain files in git:** tasks here; skills in
  [dev-environment](https://github.com/amcaughan-personal/dev-environment), which OpenCode and
  other agents read as they are.

What this gives up: features that only one company's own API has.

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
- **A rented GPU** (`ec2`): `ai start <model> --on ec2`; see below.

If the model you ask for isn't running on `local` or `ec2`, `ai` offers to start it there. A script
is never asked, and never rents anything by accident: it has to say `--rent <dollars>`.

## The rented GPU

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
copies (below) if they have the exact version, and otherwise from where they're published.

`servers/gpu.sh` is the part that serves the model, and knows nothing about AWS. On a machine with
its own NVIDIA GPU, `ai start --on local` runs it.

## Backups

Open models can be withdrawn, and so can the servers that run them. To keep a copy of either:

```bash
ai backup qwen4-35b --to s3                  # the model and its server
ai backup qwen4-35b --to s3 --only server    # or one of them
ai backup z-image/pixel-art --to s3          # one of its LoRAs
ai backups                                   # what's saved, where, and what isn't
```

`s3` is a **storage**, one of the places listed in `config.toml`. Add your own there, or in
`~/.config/ai/config.toml`:

```toml
[storage.drive]                                          # a folder
at = "/mnt/drive/ai"

[storage.backblaze]                                      # a bucket at any company that copies Amazon's S3
at = "https://s3.us-west-004.backblazeb2.com/my-bucket"
profile = "backblaze"                                    # whose keys to use, from ~/.aws/credentials
```

A model that starts looks for its files and its server separately, in each storage in turn, and uses a copy
only if it's of the exact version here. What none of them has comes from where it's published.

- **Rented AWS machines** use the buckets at Amazon, and this computer uses the rest, because copying out of
  Amazon costs money.
- **Saving to Amazon** is done by a small rented machine, for about $0.25 an hour, which deletes itself.
  Saving anywhere else is done by this computer.
- **A model's files** are kept only if they match their publisher's checksums.
- **A server** is one Docker image, about 10 GB. Without this repo, `docker load -i <model>.tar.zst` reads it.
  `whisper-large-v3-turbo`'s has the model in it, and is built for the processor of the computer that
  saved it, so it may not run on another.
- **`--frozen`** is for models too big to run here (S3 Glacier Deep Archive): about $1 a month per 1,000 GB,
  but reading one takes 12 to 48 hours and costs extra, and it's billed for at least 180 days.

## Adding things

**A backend** is an entry in `config.toml`. For example, a company's API:

```toml
[backends.some-company]
base_url = "https://api.example.com/v1"
key = { env = "SOME_COMPANY_API_KEY" }
```

**A place that `ai` can start models in**, as it does on a rented machine, also needs a Python module that
does what `connect/src/connect/place.py` lists, and a line in `where.py`. Nothing else has to change. If it
rents machines, `rented.py` already has the deadlines, costs and connection: it only needs what's different
about that company, as `ec2.py` does for AWS.

**A model** is a folder in `models/`, whose `model.toml` has its name on each backend that has it ([what else
can go in it](models/README.md)). On Bedrock, the leading open models work this way (Kimi, GLM, DeepSeek,
Qwen, MiniMax, gpt-oss, Mistral). Amazon's Nova doesn't: it isn't fully compatible with the protocol. Give
each its `price`, under `[hosted.bedrock]`: without one, `ai` can't limit what it costs. Claude isn't listed
because this AWS account can't use it on Bedrock yet.

**A model that's only for you** goes in `models/` too, hidden from git:
`echo '*' > models/<name>/.gitignore`. A backend that's only for you goes in `~/.config/ai/config.toml`,
in the same format as `config.toml`. Yours wins if both use the same name.

**A small model for this computer**, which isn't for text or isn't in Ollama, needs a `source` and `gpu_memory = 0`
under `[run]`, and a `Dockerfile` that is its whole server (see `servers/container.sh`).

**A model for the rented GPU** also needs:

1. Its `source`, at an exact version, under `[run]`.
2. Also under `[run]`, the GPU memory it needs. `ai start` picks the cheapest machine that has it.
3. A `Dockerfile` in its folder: a server at an exact version, its command as `ENTRYPOINT`, and the
   options its makers give as `CMD`. Read their page rather than copying another model's options.
   The model's place goes between the two. Run it as the image's `vllm` user, not root. Other files
   in the folder can be copied in.

**If vLLM can't run it**, write its server: a `server.py` in its folder with two functions, `load` and `make`.
Everything else that a server needs is in `servers/custom.py`, which is added when it's built. The `Dockerfile`
starts from any image that has the libraries, and runs `custom.py`. `models/ace-step-1.5` is an example. It's
rented, saved and deleted like any other.

Then start it once for real: `ai start <model>`, then `ai drill --model <model> --on ec2`, or
`ai image`, `ai speech`, `ai music` or `ai video` if it makes those. The tests here can't tell whether a model starts.

If you change the machine itself (`infra/terragrunt/modules/gpu-machine`), also ask AWS whether it
would accept it, which is free: `aws ec2 run-instances --dry-run` with the launch template and a
machine type. A Terraform plan doesn't check that.

**An agent** needs nothing if it reads the three variables. Otherwise, add an adapter.

## Tasks and the runner

A task is a folder with a prompt and the tools the model may use:

```toml
# tasks/hello/task.toml: the smoke test
description = "Write a one-line file to the workspace."
tools = ["write_file"]
prompt = """
Write a file called hi.txt containing "hi".
Then reply with one line saying whether it worked.
"""
```

`run-task` (`runner/`) is a deliberately small agent, built on
[Strands Agents](https://github.com/strands-agents/sdk-python), for narrow jobs that run on their
own. It sends a few hundred tokens where a coding agent sends thousands, so small models can keep
up, and it can do much less. `{name}` in a prompt is filled with `--var name=value`.

| Tool | Does |
|---|---|
| `list_files` | Lists the workspace |
| `read_file` | Reads a text file from the workspace |
| `write_file` | Creates or replaces a text file in the workspace |

The workspace is one S3 prefix (`s3://bucket/prefix`) or one local folder, and the model sees
nothing outside it. The tools refuse paths that leave it (absolute paths, `..`, symlinks pointing
out) and reads or writes over 1 MB. Nothing the model sends is ever built into a command. Text a
model reads can try to steer it; the short tool list, and the credentials the task runs with, limit
what that can achieve. A coding agent has no such limits: it can run commands as you.

## The swap drill

`ai drill` runs the same tasks on every model and backend, checks what they produced, and compares:
how many passed, and how long it took. It's the proof that switching still works, and what each
switch would cost. Run it after changing a model, and before relying on a new model.

```bash
ai drill --times 3                        # every task, everywhere that answers, three times each
ai drill --agent opencode --model glm-5   # through OpenCode, on one model
```

A task takes part if its `task.toml` says what it should produce, under `expect`: file names, and
what should be in them. Its `files/`, if it has any, are copied into the workspace first.

| Task | Checks |
|---|---|
| `hello` | Can it use a tool at all? |
| `extract` | Does it get the right facts out of an email, in the format asked for? |
| `tally` | Can it work through several files and keep track? |
| `edit` | Does it make one change and leave the rest alone? |

Checking only reads files: nothing a model wrote is executed. In a drill, OpenCode may only work on
files (no commands, no web), and keeps its settings and sessions apart from yours. These are small
tasks: passing them shows a model is usable, not that it's good at hard work. Models vary from run
to run, so one failure means little.

## Running in the cloud

Every commit on main gets an image in ECR, `self-hosted-ai-runner:<commit>`, for x86 and ARM, with
`ai`, `run-task`, `config.toml`, `models/` and `tasks/`:

```bash
eval "$(aws configure export-credentials --format env)"
docker run --rm -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_SESSION_TOKEN \
  -v "$PWD/work:/work" <registry>/self-hosted-ai-runner:<commit> \
  tasks/hello --model gpt-oss-20b --workspace /work
```

Starting AI workflows on the [eks-platform](https://github.com/amcaughan-personal/eks-platform)
cluster (schedules, buckets, roles, GPU nodes) is a separate layer that uses this image, and
belongs in [ai-workflows](https://github.com/amcaughan-personal/ai-workflows). Nothing here depends
on Kubernetes. A role that uses Bedrock this way needs `bedrock:CallWithBearerToken` as well as
permission to invoke the models.

## Layout

```
models/        a folder for each model: everything about it, and the server that runs it
config.toml    the backends, and the storages for saved copies
AGENTS.md      for an agent that changes this repo: where to look, the rules, and what's surprising
connect/       the `ai` command: makes the connection, starts the agent
runner/        the `run-task` agent, and the image. Knows nothing about where models run
servers/       what starts a model's server: gpu.sh, on a rented machine or this one, and
               ollama.sh and container.sh, on this one without a GPU. storage.sh finds saved copies, and
               save.py makes them. custom.py is the shared half of the servers that we write ourselves
tasks/         tasks, with what they should produce, for the runner and the drill
infra/         Terragrunt. live/registry/runner: the image's registry. live/ec2: what a rented GPU
               machine starts from (its settings and roles; `ai start` makes the machine itself).
               live/models: the bucket of saved models
```

Infrastructure changes get a plan comment on pull requests and apply from main after approval
(`infra-production`); a daily drift check fails if AWS differs from main.

## Roadmap

1. **Switch by flag.** Done: OpenCode and the runner, on Bedrock, this computer and a GPU.
2. **Prove it.** Done: `ai drill`. Still to come: tasks taken from real work.
3. **A rented GPU.** Done: `ai start`, for text, pictures, speech, music and video. `ai` offers to rent one when it's
   needed. Still to come: one command that tests a new model, bigger models on bigger
   machines, and a second company to rent from (RunPod).
4. **AI workflows on EKS** (*ai-workflows, eks-platform*). Tasks as Jobs on the cluster: first on
   Bedrock, then with a model server beside the task in the same pod, on a GPU node that exists
   only while it runs.

## Development environment

Open the repo in its dev container (VS Code: *Reopen in Container*). It's the org's base
image (Ubuntu, AWS CLI, [mise](https://mise.jdx.dev)) plus the tools listed in
`.tool-versions`; add tools there as the repo needs them. Python projects also set
`.python-version`.

## Checks

Every pull request runs the org's shared security scan: leaked secrets (gitleaks),
vulnerable dependencies (Trivy), workflow problems (actionlint) and infrastructure
misconfigurations such as in the Dockerfiles and Terraform (Checkov). It also runs lint,
format checks and tests for `connect/` and `runner/` (`uv run pytest` in each), which load every
model and task in the repo, Terraform and Terragrunt formatting, and a Terragrunt plan when
`infra/` changes.

`pre-commit install` adds the same secret check to every local commit.
