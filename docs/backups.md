# Backups

Open models can be withdrawn, and so can the servers that run them. To keep a copy of either:

```bash
ai backup qwen4-35b --to s3                  # the model and its server
ai backup qwen4-35b --to s3 --only server    # or one of them
ai backup z-image/pixel-art --to s3          # one of its LoRAs, or one that you trained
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
