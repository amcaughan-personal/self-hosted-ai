# self-hosted-ai

A small platform for AI tasks that run on whatever model fits: Claude on Bedrock, another
company's API, or an open-weight model on a GPU that exists only while it's needed. Where a
model runs is one entry in `models.yaml`; a task never changes when its model moves.

It's built from the bottom up. Today it runs one **task** (a prompt, the tools the model may
use, and a workspace to use them in) with one model. Next it runs tasks on the
[eks-platform](https://github.com/amcaughan-personal/eks-platform) cluster, then on self-hosted
models, and only then chains tasks into pipelines. The first pipeline will turn a court opinion
into a podcast.

## A task

```yaml
# tasks/hello/task.yaml
description: Write a one-line file to the workspace.
tools: [write_file]
prompt: |
  Write a file called hi.txt containing "hi".
  Then reply with one line saying whether it worked.
```

From the repo root, with an AWS session (`AWS_REGION=us-east-2`) for Bedrock and S3:

```bash
alias run-task='uv run --project runner run-task'
run-task tasks/hello --model claude --workspace s3://<bucket>/hello   # Claude on Bedrock
run-task tasks/hello --model laptop --workspace ./work/hello          # Ollama on your machine
```

The runner ([Strands Agents](https://github.com/strands-agents/sdk-python)) sends the prompt to
the model, runs the tool calls the model asks for, and repeats until the model is done. The
model's text and tool calls stream to the terminal, then a summary: tokens and tool calls.
`{name}` in a prompt is filled with `--var name=value`.

## Models

```yaml
# models.yaml
claude:
  provider: bedrock
  model_id: us.anthropic.claude-opus-5-5

laptop:
  provider: openai-compatible
  base_url: http://localhost:11434/v1
  model_id: qwen3:8b
```

| Provider | Reaches | Credentials |
|---|---|---|
| `bedrock` | Any model on Amazon Bedrock | The AWS session (on the cluster: the pod's role) |
| `openai-compatible` | Any server speaking the OpenAI chat API: OpenAI, Ollama, vLLM, most hosts | `api_key_env` names the variable holding the key; servers of our own need none |

The same task runs unchanged on either. What can differ is the result: open models are less
dependable at calling tools, and comparing them is part of the point.

## Tools and safety

A task gets only the tools it lists, from a short list kept in this repo:

| Tool | Does |
|---|---|
| `list_files` | Lists the workspace |
| `read_file` | Reads a text file from the workspace |
| `write_file` | Creates or replaces a text file in the workspace |

The workspace is one S3 prefix or one local folder. The model never sees anything outside it,
and what it sends the tools is data, never code: a path and some text, passed to S3's API or
Python's file functions as values. Nothing is built into a command or a shell line, so there is
nothing to inject into. The tools refuse paths that leave the workspace (absolute paths, `..`,
symlinks pointing out) and reads or writes over 1 MB.

Text the model reads (a document, a web page) can try to steer it; the tool list is what limits
what that can achieve. The AWS credentials a task runs with set the outer limit: on the cluster,
a role that may only read and write its own prefix.

A general tool (a shell, Python, any AWS API) is added only when a task needs it, on purpose,
with its own limits; none is picked up by name from a library.

## Layout

```
runner/        the runner: a Python package (Strands), its tests, and later its image.
               Never names a specific task or model
models.yaml    every model a task can use, and where it runs
tasks/<name>/  task.yaml: one task's prompt and tools
```

## Roadmap

Each step is small and ends with something verified. Some are pull requests to eks-platform
(marked *platform*).

1. **A task on Bedrock.** Done with a local workspace (on Amazon Nova, while Claude access is
   pending). Next: Claude model access on Bedrock, and an S3 workspace.

2. **The same task on an open model on your machine** (Ollama). Find out how well small open
   models call tools.

3. **Tasks on the cluster.** The runner as an image, run as a Kubernetes Job. The tenant
   (*platform*), the bucket, and a pod role that may only use its workspace prefix.

4. **Self-hosted models on the cluster.** GPUs on the cluster (*platform*: a GPU node pool,
   the NVIDIA device plugin). A vLLM server started for a task and deleted after it; its
   `models.yaml` entry says how to start it. Weights cached in S3; measure the cold start.

5. **Real tasks.** An adversarial review of one of the org's repos (one agent finds issues, a
   second disputes them, a third writes the report). Then the podcast's steps one at a time:
   split an opinion by author, write a script, voice it (text-to-speech models join
   `models.yaml`).

6. **Pipelines.** Chain tasks once there are tasks to chain: each task's workspace output
   becomes the next one's input. How (a workflow engine on the cluster, or something smaller)
   is decided then, from what the real tasks need.

7. **Guardrails, throughout.** The GPU node pool's limit and the tenant's GPU quota cap spend;
   cluster-down cleans up whatever a task leaves running.

## Not goals

- Serving live, low-latency traffic: that needs a warm endpoint, which this never keeps.
- Training models.
- Keeping history between clusters: outputs live in S3; everything else is rebuilt.

## Development environment

Open the repo in its dev container (VS Code: *Reopen in Container*). It's the org's base
image (Ubuntu, AWS CLI, [mise](https://mise.jdx.dev)) plus the tools listed in
`.tool-versions`; add tools there as the repo needs them. Python projects also set
`.python-version`.

## Checks

Every pull request runs the org's shared security scan: leaked secrets (gitleaks),
vulnerable dependencies (Trivy), workflow problems (actionlint) and infrastructure
misconfigurations such as in the dev container's Dockerfile (Checkov). It also runs the
runner's lint, format check and tests (`cd runner && uv run pytest`), which load every task
and model in the repo.

`pre-commit install` adds the same secret check to every local commit.
