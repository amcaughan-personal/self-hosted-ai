# LoRAs: teach a model something new

A LoRA is a small file that teaches a model something new, such as a way of drawing. It works only with the
model it was made for. So far, only `z-image` can use them or be taught.

## Use one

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

Most LoRAs made with [ai-toolkit](https://github.com/ostris/ai-toolkit) work. For another kind, `ai` says that
it can't use it. Check the licence of each one you add. To keep one to yourself, hide it from git as you would a
model: `echo '*' > models/<model>/loras/<name>/.gitignore`.

### Where one comes from

| `source` | Where that is |
|---|---|
| `"<maker>/<name>@<commit>"` | Hugging Face, in that exact version. `huggingface:` in front is optional |
| `"mine:klee.safetensors"` | a file in one of your [storages](backups.md): a folder, a drive or a bucket |
| `"step-02000.safetensors"` | a file beside `lora.toml`, or anywhere on this computer |

So for a folder of your own that git doesn't see, put this in `~/.config/ai/config.toml`:

```toml
[storage.mine]
at = "~/loras"
```

One from Hugging Face is taken from a storage instead if `ai backup` has put it there. For the other two, a
`sha256 = "<checksum>"` line in `lora.toml` makes `ai` refuse any other file. `sha256sum <file>` prints it.

## Train one

```bash
ai train z-image klee ~/pictures/klee    # or `ai`, then "Teach a model something new"
ai image "a lighthouse in a storm" --lora klee
```

This is how one learned to paint like Paul Klee, from 20 of his pictures. It took 53 minutes and cost $1.64. Each
row is the same four requests, later in the training:

![The same four pictures before training, and at steps 500, 1000, 1500 and 2000](images/training.jpg)

### 1. Collect examples

Put 15 to 30 pictures in a folder. What they have in common is what it learns, so:

- Vary everything else. If each one has a cat, it learns cats too.
- Leave out poor ones: a few good pictures work better than many mixed ones.
- Crop out frames, borders and signatures, or it paints those as well.

Only use pictures that you may use, and don't teach it a person who hasn't agreed.

### 2. Describe each one

Beside each picture, put a text file with the same name and a plain sentence about what's in it:

```
klee/
  01.jpg
  01.txt    a cat sitting on a wall
  02.jpg
  02.txt    three houses beside a road
```

**Don't mention the thing that you're teaching.** Whatever the sentence leaves out is what it learns. So that's
"a cat sitting on a wall", not "a cat in the style of Paul Klee". It works without descriptions, but worse.

### 3. Train it

`ai train <model> <name> <folder>` says how long it will take, and asks before renting a machine. It takes about an
hour and $2, and the machine is deleted at the end.

You can close the terminal, and the same command comes back to it. Do that soon: the machine is deleted 30 minutes
after it's done, and what wasn't fetched by then is lost.

| Option | What it's for |
|---|---|
| `--try "<what>"` | your own test pictures, instead of the usual four. Repeat it for more |
| `--set steps=1500` | how long to train. The usual number is in the model's `model.toml` |
| `--set save_every=250` | keep a version, and make the test pictures, more often |
| `--begin "<words>"` | what switches it on. `--lora` adds it to your prompt, so you never have to type it |
| `--rent <dollars>` | agree beforehand to pay up to this much, for a script |

### 4. Choose the best version

Everything goes in `~/ai-output/z-image-turbo/loras/<name>/`, so it never reaches git:

| File | What it is |
|---|---|
| `compare.jpg` | all the test pictures, a row for each step, as above |
| `step-02000.safetensors` | the LoRA at that step |
| `lora.toml` | which of those to use |

It uses the last one. If an earlier one looks better, put its name after `source` in `lora.toml`.

| What you see | What to do |
|---|---|
| The last row looks much like the first | It hasn't learned enough: use more steps |
| It ignores what you ask for, or copies your pictures | It has learned too much: use an earlier step, or `--lora <name>:0.8` |
| Something that you didn't want is in every picture | It's in your examples: take it out, or describe it |

The folder is the only copy, so save the version that it uses if you'd miss it:

```bash
ai backup z-image/klee               # copy it to where [backup] says
ai backup z-image/klee --from s3     # bring it back, on any computer
```

### Another kind of model

The steps are the same for a voice, music or video, but none of those is set up yet. Each needs a `[train]` section
and a small server that does the training: see [`models/README.md`](../models/README.md).
