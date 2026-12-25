# Adding a model, a backend or a place

Each takes a small folder or file.

**A backend** is an entry in `config.toml`. For example, a company's API:

```toml
[backends.some-company]
base_url = "https://api.example.com/v1"
key = { env = "SOME_COMPANY_API_KEY" }
```

**A place that `ai` can start models in**, as it does on a rented machine, also needs a Python module that
does what `connect/src/connect/place.py` lists, and a line in `where.py`. Nothing else has to change. If it
rents machines, `rented.py` already has the deadlines, costs and connection: it only needs what's different
about that company, as `ec2.py` does for AWS and `runpod.py` for Runpod.

**A model** is a folder in `models/`, whose `model.toml` has its name on each backend that has it ([what else
can go in it](../models/README.md)). On Bedrock, the leading open models work this way (Kimi, GLM, DeepSeek,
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

**A LoRA**, or training for another model: see [LoRAs](loras.md).

**An option** of a model, such as its size, is a line under `[options]` in its `model.toml`. The menu, the help and
the commands then have it.

**An agent** needs nothing if it reads the three variables. Otherwise, add an adapter.
