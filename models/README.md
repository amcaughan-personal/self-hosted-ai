# Models

Each model has a folder here, named after it:

| File | What it's for |
|---|---|
| `model.toml` | everything about the model (below) |
| `Dockerfile` | the server that runs it, with its options, if we can run it ourselves |
| `server.py` | the model's half of a server of our own, if vLLM can't run it (`servers/custom.py`) |
| `prompt.md` | how to write its prompts, if it has a `writer` |
| `loras/<name>/lora.toml` | a LoRA for it: its `source`, and the words that prompts have to `begin` with, if any |

Other files are for the Dockerfile to copy in.

**To keep one to yourself**, so that it never reaches git, hide its whole folder, name included:

```bash
echo '*' > models/<name>/.gitignore
```

Git has no copy of a hidden one, and `git clean -x` deletes it, so back it up.

## `model.toml`

The first lines are for choosing it. Then a section for each other thing, and only the ones it needs:

| Section | What's in it |
|---|---|
| `[run]` | we run it: where it comes from, and what computer it needs |
| `[hosted.<backend>]` | a company runs it: its name there, and its price |
| `[prompt]` | how your words are put to it |
| `[options]` | what else it can be told, such as the size |
| `[train]` | how `ai train` teaches it something |

It has `[run]`, `[hosted.<backend>]`, or both. It never names a place that rents machines, only what it needs, so a
new place can run every model that fits.

**For choosing it:**

- `alias`: a shorter name, such as `wan-big`. It works wherever the full name does, and is what lists and the
  menu show. Backups and output folders keep the full name.
- `about`: a few words to choose it by, such as what it's the best at of those here.
- `makes`: `images`, `speech`, `music`, `video` or `transcripts`, if it doesn't write text.
- `default`: `true` for the one to use when `--model` isn't given. One for each thing that models make.
- `does`: what it can do, if that's more than making something `new` from words. A list, or a few words
  about how it does each. For images: `new`, `change` a picture, `redraw` one in another style. For
  speech: `new`, `copy-voice`. For music: `new`, or a `song` with your lyrics. For video: `new`, `animate` a
  picture. The menu is made from these.
- `context`: for one that writes text, the most tokens it can take per request.

**`[run]`**, if we can run it ourselves:

- `source`: where it comes from, at an exact version: a Hugging Face `model@commit`.
- `gpu_memory`: the memory its GPU needs, in GB. `0` if it needs no GPU: its `Dockerfile` is then its whole
  server, and it runs only on this computer.
- `memory`: the ordinary memory it needs, in GB, if that's a lot.
- `ollama`: a smaller copy of it in [Ollama](https://ollama.com/library), for a computer without that GPU.
- `loras`: `true` if `--lora` works with it. Its `Dockerfile` then has to add `servers/incoming.py`, which takes
  the files. Example: `z-image-turbo`.
- `[run.lora_names]`: only if LoRAs for it call its parts something else than its server does. Each line is the end of a
  name in the file, and what the server calls it. Example: `wan2.2-5b`.

**`[hosted.<backend>]`**, for each backend in `config.toml` that has it. The first is used when `--on` isn't given:

- `id`: what that backend calls it.
- `price`: dollars per million tokens: `input`, `output`, and if it has them `cache_read` and `cache_write`.
  Without it, `ai` can't say what something cost, or limit it.
- `limit`: the most dollars that one session may cost (default: 5). `--max-cost` changes it for one session.

**`[prompt]`**:

- `tips`: how to get the best from it, a sentence for each. `ai help <model>` and the menu show them.
- `voice`: for speech, how to put a description of the voice in the text, if that's how it's told.
- `writer`: for video, a text model that turns your sentence into the prompt, for one that doesn't take
  plain sentences:

  ```toml
  [prompt.writer]
  model = "gpt-oss-20b"      # which text model. One that sees pictures, if this can start from one
  backend = "bedrock"        # where it runs
  rules = "prompt.md"        # what it's told: a file in this folder
  send = { original_prompt = "prompt", duration_sec = "seconds" }  # its request, as JSON: names, and what they hold
  answer = "refined_prompt"  # where the finished prompt is in the JSON that it answers with
  ```

**`[options]`**: everything else that it can be told, for one that doesn't write text. The menu, `ai help` and the
commands all come from this, so an option called `bpm` is `/bpm` in the menu and `--bpm` in a command. Use the
name that the model's server has for it. Each can have:

- `about`: what it does, in a few words.
- `usual`: what's sent if you don't say. Without it, nothing is, and the server decides.
- `values`: some to pick from in the menu. Any other can be typed.
- `for`: if it's only for one of the things that the model `does`, which one.

```toml
[options]
size = { about = "width x height", values = ["1024x1024", "1280x720"] }
strength = { about = "up to 1, which keeps less of the picture", usual = 0.8, for = "redraw" }
```

**`[train]`**, if `ai train` can make LoRAs for it. It needs `loras = true` under `[run]` too. The server that does it
is the same for every model (`servers/train`), so this is all there is to it. Examples: `z-image-turbo`, `wan2.2-5b`.

- `examples`: what it learns from: `["pictures"]`, `["videos"]` or both.
- `gpu_memory`, `memory`: as under `[run]`, but for training.
- `source`: what to train, if that's not the same as what `[run]` uses.
- `steps`: how long to train.
- `save_every`: after how many steps to keep a version, and make the test pictures.
- `seconds`: how long a step takes, to say beforehand how long it will be.
- `try`: the tests to make, to compare the versions.
- `[train.toolkit]`: what [AI Toolkit](https://github.com/ostris/ai-toolkit) is told about this model, by its own names. Each
  part (`model`, `datasets`, `train`, `sample`, `network`) is added to what `servers/train/server.py` usually says. It needs at
  least `model = { arch = "<what AI Toolkit calls this kind>" }`. A file can be `<maker>/<name>@<commit>/<file>`, and is
  fetched from Hugging Face.
