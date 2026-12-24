# Tasks and the drill

Small jobs for a small agent, and how to compare models with them.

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

## In the cloud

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
