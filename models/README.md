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

- `alias`: a shorter name, such as `wan-big`. It works wherever the full name does, and is what lists and the
  menu show. Saved copies and output folders keep the full name.
- `about`: a few words to choose it by.
- `makes`: `images`, `speech`, `music`, `video` or `transcripts`, if it doesn't write text.
- `default`: `true` for the one to use when `--model` isn't given. One for each thing that models make.
- `ids`: what each backend that has it calls it. The first is used when `--on` isn't given. A model with
  `serve` is also on `ec2`, and on `local` if this computer has a big enough GPU.
- `price`: for a backend that charges by the token, dollars per million: `input`, `output`, and if it has them
  `cache_read` and `cache_write`. Without it, `ai` can't say what something
  cost, or limit it.
- `limit`: with a `price`, the most dollars that one session may cost (default: 5). `--max-cost` changes it
  for one session.
- `context`: the most tokens it can take per request.
- `settings`: what to send with every request, for one that doesn't write text. Those under the name
  of something it `does` are only for that.
- `does`: what it can do, if that's more than making something `new` from words. A list, or a few words
  about how it does each. For images: `new`, `change` a picture, `redraw` one in another style. For
  speech: `new`, `copy-voice`. For music: `new`, or a `song` with your lyrics. For video: `new`, `animate` a picture. The menu is made from these.
- `choices`: settings that the menu offers, with the values to pick from.
- `loras`: `true` if `--lora` works with it. Its `Dockerfile` then has to add `servers/incoming.py`, which takes
  the files. Example: `z-image-turbo`.
- `voice`: for speech, how to put a description of the voice in the text, if that's how it's told.
- `writer`: for video, a text model that turns your sentence into the prompt, for one that doesn't take
  plain sentences:

  ```toml
  [writer]
  model = "gpt-oss-20b"      # which text model. One that sees pictures, if this can start from one
  backend = "bedrock"        # where it runs
  rules = "prompt.md"        # what it's told: a file in this folder
  send = { original_prompt = "prompt", duration_sec = "seconds" }  # its request, as JSON: names, and what they hold
  answer = "refined_prompt"  # where the finished prompt is in the JSON that it answers with
  ```

For one that we can run ourselves:

- `source`: where it comes from, at an exact version: a Hugging Face `model@commit`.
- `serve`: the GPU memory (`gpu_memory`) and ordinary memory (`memory`) it needs, in GB. `server` is the script in
  `servers/` that runs it: `gpu` if it isn't given, or `container` for a small one whose `Dockerfile` is its
  whole server. That one runs only on this computer.
