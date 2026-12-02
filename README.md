# self-hosted-ai

A small platform for AI tasks that run on whatever model fits: Claude on Bedrock, another
company's API, or an open-weight model on a GPU that exists only while it's needed. Where a
model runs is one entry in `models.yaml`; a task never changes when its model moves.

The platform is the agent machinery: the runner, its tools, the model catalog, and the model
servers. The work itself lives in **workflows**, in their own repos, which build on it: a
workflow brings its tasks and owns its AWS resources (buckets, secrets, the role its tasks run
as). Everything runs on the [eks-platform](https://github.com/amcaughan-personal/eks-platform)
cluster, or on your own machine while you write a task.

Today the runner runs one task with one model on your machine; the rest is planned (marked
*planned*), in the order of the [roadmap](#roadmap).

## Platform and workflows

```
PLATFORM (this repo)                              A WORKFLOW (its own repo)
────────────────────                              ─────────────────────────
runner image ────────── FROM ──────────────────►  workflow image: runner + its tasks
  run-task, tools, models.yaml                      (+ its own tools)
agent-task Helm chart ── used in k8s/ ─────────►  values: its tasks, schedules, role
weights bucket ──────── read by its pod role ──►  infra/: its buckets, secrets, roles
                                                  eks-platform: gitops/tenants/<workflow>
```

| The platform provides | A workflow brings |
|---|---|
| The runner and its image: the agent loop, the built-in tools, `models.yaml` | Tasks: prompts, which tools and models each uses |
| Starting and stopping self-hosted model servers | Its own tools, if it needs any |
| The `agent-task` Helm chart: a Job per task, schedules, limits | Its AWS resources: buckets, secrets, and the pod role its tasks run as |
| The weights bucket, which any workflow's pod role may read | Its namespace and quota (GPUs included), as an eks-platform tenant |

A workflow can't define models, only name them: which models exist, and where they run, is the
platform's, versioned with the runner image.

## A task

```yaml
# tasks/hello/task.yaml: the platform's smoke test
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
`{name}` in a prompt is filled with `--var name=value`; longer instructions go in the workspace
as a file the task reads.

Tasks that need no decisions, such as transcribing a folder of audio, will be able to skip the
agent: `kind: transcribe` (or `speak`, `image`) is one direct model call, a file in and a file
out (*planned*).

## Models

```yaml
# models.yaml
claude:
  provider: bedrock
  model_id: us.anthropic.claude-opus-5-5

nova-lite:
  provider: bedrock
  model_id: us.amazon.nova-2-lite-v1:0

laptop:
  provider: openai-compatible
  base_url: http://localhost:11434/v1
  model_id: qwen3:8b
```

| Provider | Reaches | Credentials |
|---|---|---|
| `bedrock` | Any model on Amazon Bedrock | The AWS session (on the cluster: the pod's role) |
| `openai-compatible` | Any server speaking the OpenAI API: OpenAI, Ollama, vLLM, most hosts | `api_key_env` names the variable holding the key; servers of our own need none |

The same task runs unchanged on either. What can differ is the result: open models are less
dependable at calling tools, and comparing them is part of the point.

*Planned:*

- **Types.** Each model gets a `type`: `chat` (today's), `image`, `transcription` or `speech`,
  each reached through its OpenAI-style endpoint or Bedrock.
- **Self-hosted servers.** An entry with `server:` (image, weights in the weights bucket, GPUs)
  is started by the runner for the task that uses it: a Deployment and Service in the task's own
  namespace, owned by the task's pod so Kubernetes deletes them even if the runner dies, and
  deleted when the task ends. Karpenter adds a GPU node for it and removes it after. vLLM for
  chat models, Kokoro for speech, a Whisper server for transcription, a small server of our own
  for images.

## Tools and safety

A task gets only the tools it lists:

| Tool | Does |
|---|---|
| `list_files` | Lists the workspace |
| `read_file` | Reads a text file from the workspace |
| `write_file` | Creates or replaces a text file in the workspace |
| `generate_image`, `transcribe`, `speak` | (*planned*) Call a model of that type; files go to and from the workspace |

The workspace is one S3 prefix or one local folder. The model never sees anything outside it,
and what it sends the tools is data, never code: a path and some text, passed to S3's API or
Python's file functions as values. Nothing is built into a command or a shell line, so there is
nothing to inject into. The tools refuse paths that leave the workspace (absolute paths, `..`,
symlinks pointing out) and reads or writes over 1 MB.

Text the model reads (a document, a web page) can try to steer it; the tool list is what limits
what that can achieve. The credentials a task runs with set the outer limit: on the cluster,
its workflow's pod role, which reaches only that workflow's resources.

A general tool (a shell, Python, any AWS API) is added only when a task needs it, on purpose,
with its own limits; none is picked up by name from a library. A workflow's own tools (for
example one that reads its GitHub token from its Secrets Manager) live in its repo, are
reviewed there, and load only for tasks that list them (*planned*).

## A run on the cluster (*planned*)

```
cluster-up → a task's CronJob fires (or: kubectl create job --from=cronjob/<task>)
  → pod: the workflow's image, its pod role
      → self-hosted model? the runner starts its server in this namespace → GPU node appears
      → agent loop: model ⇄ tools, in the workflow's bucket
      → transcript and summary written to the workspace
      → server deleted → GPU node removed
cluster-down
```

Tasks are baked into the workflow's image, so one commit is one version of its tasks, tools and
the runner it builds on. The `agent-task` chart renders, per task, a CronJob (suspended when the
task has no schedule, so it only runs when started by hand), plus a Role that lets the runner
create and delete model servers in its own namespace, a deadline, and cleanup of finished Jobs.

Locally, the same image runs with `docker run`, with your AWS session and a local folder as the
workspace.

## Layout

```
runner/        the runner: a Python package (Strands), its tests, and its image (Dockerfile).
               Never names a specific task or model
models.yaml    every model a task can use, and where it runs
tasks/hello/   the platform's smoke test; real tasks live in workflow repos
infra/         Terragrunt. modules/: one AWS building block each. live/<group>/<unit>/: one
               instance of a module. Today: live/registry/runner, the runner image's registry
```

Every commit on main gets a runner image in ECR, `self-hosted-ai-runner:<commit>`, built for
x86 and ARM (the `images` workflow). It runs the same way locally:

```bash
docker run --rm -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY -e AWS_SESSION_TOKEN \
  -e AWS_REGION=us-east-2 -v "$PWD/work:/work" <registry>/self-hosted-ai-runner:<commit> \
  /app/tasks/hello --model nova-lite --workspace /work
```

(`eval "$(aws configure export-credentials --format env)"` puts your session in those
variables.) Infrastructure changes get a plan comment on pull requests and apply from main
after approval (`infra-production`); a daily drift check fails if AWS differs from main.

## Roadmap

Each step is small and ends with something verified. Some are pull requests to eks-platform
(marked *eks-platform*) or a workflow repo (marked *workflow*).

1. **One task, one model, on your machine.** Done: on Bedrock (Amazon Nova) and on an open
   model through Ollama, with a local workspace; Claude on Bedrock once the account can use it.

2. **The runner image.** Built per commit and pushed to ECR; its registry is this repo's first
   Terraform, applied by CI with its roles from personal-infra.

3. **The first workflow repo** (*workflow*). Its CI roles in personal-infra, its bucket and pod
   role, and the hello task against its S3 bucket, run locally.

4. **Tasks on the cluster.** The workflow as an eks-platform tenant (*eks-platform*), the
   `agent-task` chart, and hello as a Job on the cluster, on Bedrock.

5. **Self-hosted models on the cluster.** GPUs (*eks-platform*: a GPU node pool, the NVIDIA
   device plugin), the weights bucket, and the runner starting a vLLM server for a task.
   Measure the cold start.

6. **Real tasks** (*workflow*). An adversarial review of one of the org's repos: one agent
   finds issues, a second disputes them, a third writes the report. Then the podcast's steps,
   one at a time, adding model types (speech first) as they're needed.

7. **Pipelines.** Chain tasks once there are tasks to chain: each task's workspace output
   becomes the next one's input. First as steps the runner works through in one Job; a
   workflow engine only if retrying single steps or fanning out proves to matter.

8. **Guardrails, throughout.** The GPU node pool's limit and each workflow's GPU quota cap
   spend; model servers are owned by their task's pod; cluster-down cleans up whatever is left.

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
misconfigurations such as in the Dockerfiles and Terraform (Checkov). It also runs the
runner's lint, format check and tests (`cd runner && uv run pytest`), which load every task
and model in the repo, Terraform and Terragrunt formatting, and a Terragrunt plan when
`infra/` changes.

`pre-commit install` adds the same secret check to every local commit.
