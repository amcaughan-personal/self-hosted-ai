# Backups

Open models can be withdrawn, and so can the servers that run them. To keep a copy of either:

```bash
ai backup qwen4-35b                  # the model and its server
ai backup qwen4-35b --only server    # or one of them
ai backup z-image/pixel-art          # one of its LoRAs, or one that you trained
ai backup --all                      # everything that isn't saved yet. It says what that costs, and asks
ai backups                           # what's saved, where, and what isn't
ai backup --check                    # what would still work if you had nothing but these copies
```

*Back something up* in the [menu](menu.md) does the same. Nothing is saved until you ask.

It goes to a **storage**: a folder, a drive or a bucket. `s3` is the one that's in `config.toml`. Add your own
there, or in `~/.config/ai/config.toml`, which isn't in git:

```toml
[storage.drive]                                          # a folder
at = "/mnt/drive/ai"

[storage.backblaze]                                      # a bucket at any company that copies Amazon's S3
at = "https://s3.us-west-004.backblazeb2.com/my-bucket"
profile = "backblaze"                                    # whose keys to use, from ~/.aws/credentials
```

## What goes where

`[backup]`, in the same files, says which storage each thing goes to. `--to <storage>` is for something else, once.

```toml
[backup]
models = "s3"
servers = "s3"
loras = ["drive", "s3"]    # more than one is fine
wan-big = "drive"          # one model, with its server, can differ. [] is for not at all
"z-image/klee" = "drive"   # and so can one LoRA
```

`ai backups` lists what each storage should have and doesn't.

A LoRA can also be used straight from a storage: see [LoRAs](loras.md#where-one-comes-from).

## How copies are used

A model that starts looks for its files and its server separately, in each storage in turn, and uses a copy
only if it's of the exact version here. What none of them has comes from where it's published.

- **Rented AWS machines** use the buckets at Amazon, and this computer uses the rest, because copying out of
  Amazon costs money.
- **Saving to Amazon** is done by a small rented machine, for about $0.25 an hour, which deletes itself.
  Saving anywhere else is done by this computer.
- **A model's files** are kept only if they match their publisher's checksums.
- **A server** is a Docker image, about 12 GB. Most are built on the same few, so each layer is saved once, in
  `servers/layers/`, and another server like it adds almost nothing. Deleting one from a storage by hand means its
  two files, `servers/<model>.json` and `.tar.zst`. `ai backups` then says if there are layers that no server uses.
- **Without this repo**, `cat` the `parts` that `servers/<model>.json` lists, in that order, into `docker load`.
- **`whisper-large-v3-turbo`**'s server has the model in it, and is built for the processor of the computer that
  saved it, so it may not run on another.
- **Training** isn't covered yet: `ai train` still downloads the server that does it.
- **`--frozen`** is for models too big to run here (S3 Glacier Deep Archive): about $1 a month per 1,000 GB,
  but reading one takes 12 to 48 hours and costs extra, and it's billed for at least 180 days.
