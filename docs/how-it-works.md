# How it works

The parts, where they are, and what's next.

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

## Layout

```
models/        a folder for each model: everything about it, and the server that runs it
config.toml    the backends, and the storages for saved copies
docs/          how to use it, a page for each topic
AGENTS.md      for an agent that changes this repo: where to look, the rules, and what's surprising
connect/       the `ai` command: makes the connection, starts the agent
runner/        the `run-task` agent, and the image. Knows nothing about where models run
servers/       what starts a model's server: gpu.sh, on a rented machine or this one, pod-boot.sh, in a
               rented container (Runpod), and ollama.sh and container.sh, on this one without a
               GPU. storage.sh finds saved copies, and save.py makes them. custom.py is the shared half of
               the servers that we write ourselves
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
3. **A rented GPU.** Done: `ai start`, for text, pictures, speech, music and video, from AWS or Runpod. `ai` offers to
   rent one when it's needed. Still to come: one command that tests a new model, and bigger models on bigger
   machines.
4. **AI workflows on EKS** (*eks-platform*). Tasks as Jobs on the cluster: first on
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
