# self-hosted-ai

A small platform for AI pipelines: chains of steps where some steps are models (an LLM, an
agent with tools, text-to-speech, image generation) and others are plain code. Each pipeline is
one YAML file. Each model is a name, and one line in `models.yaml` says where it runs: Bedrock,
another company's API, or an open-weight model on a GPU that exists only for the steps that use
it.

It's a tenant of [eks-platform](https://github.com/amcaughan-personal/eks-platform) and runs
whenever the cluster does. Nothing in it is always on: GPU nodes come up for a step and go away
after it, and a run's results land in S3.

The first pipeline turns a court opinion into a podcast: an open LLM splits the opinion by
author (majority, concurrences, dissents), a model writes a script for each part, a
text-to-speech model voices it, and the parts are mixed into an MP3.

Nothing here is built yet; the [roadmap](#roadmap) says in what order it will be.

## A pipeline

```yaml
# pipelines/opinion-podcast/pipeline.yaml
inputs:
  opinion: s3://<bucket>/inbox/<docket>.pdf

steps:
  extract:                            # plain code
    kind: container
    run: pdftotext {{ inputs.opinion }} opinion.txt
    output: { file: opinion.txt }

  split:                              # one LLM call with a structured answer
    kind: llm
    model: open-llm                   # a name from models.yaml
    needs: [extract]
    input: { file: opinion.txt }
    prompt: prompts/split.md
    output: { file: sections.json, schema: schemas/sections.json }

  script:                             # an agent, once per section, in parallel
    kind: agent
    model: writer
    needs: [split]
    for_each: steps.split.output
    role: reader                      # the IAM role its tools act with
    tools: [read_file, list_files]
    prompt: prompts/script.md
    output: { file: "scripts/{{ item.index }}.md" }

  voice:
    kind: tts
    model: narrator
    needs: [script]
    for_each: steps.split.output
    input: { file: "scripts/{{ item.index }}.md" }
    output: { file: "audio/{{ item.index }}.wav" }

  mix:
    kind: container
    needs: [voice]
    run: python mix.py audio/ episode.mp3       # ffmpeg
    output: { file: episode.mp3 }
```

A pipeline is a folder: `pipeline.yaml` plus its `prompts/`, `schemas/` and the code its
container steps run. Steps share a run folder, `s3://<bucket>/runs/<pipeline>/<run-id>/`: each
step reads earlier steps' outputs from it and writes its own there. A step whose output is a
JSON list can fan out the steps after it, one per item.

| Step kind | Does |
|---|---|
| `llm` | One model call; with `schema`, the answer must be JSON that matches it |
| `agent` | A model calling tools in a loop until its output matches the schema |
| `tts` / `stt` | Text to speech / speech to text |
| `image` | Image generation |
| `container` | Any code: an API call, ffmpeg, a script. The runner image, or another |

## Models

```yaml
# models.yaml
open-llm:
  type: chat
  self_hosted:
    image: vllm/vllm-openai
    weights: s3://<bucket>/weights/<model>
    gpu: 1x L40S
    args: [--enable-auto-tool-choice, --tool-call-parser, hermes]

writer:
  type: chat
  bedrock: { model: <model id> }

narrator:
  type: speech
  self_hosted:
    image: <Kokoro-FastAPI image>
    gpu: 1x L4
```

Every model is reached through one gateway, the [LiteLLM](https://github.com/BerriAI/litellm)
proxy, which speaks the OpenAI API (`/v1/chat/completions`, `/v1/audio/speech`,
`/v1/audio/transcriptions`, `/v1/images/generations`) whatever is behind it. So moving a model
between Bedrock, another provider and a GPU of our own changes `models.yaml` and nothing else.
The gateway also records each call's tokens and cost, tagged with the run.

Self-hosted models run behind servers that speak that API too: vLLM for LLMs, Kokoro-FastAPI
for speech. Where no standard server exists (image generation), this repo has a small one of
its own in `model-servers/`.

## How a run works

1. `argo submit --from workflowtemplate/opinion-podcast -p opinion=s3://...` (or a schedule).
2. Before the first step that uses a self-hosted model, the run starts that model's server.
   Karpenter adds a GPU node for it, and the weights stream in from S3.
3. Each step runs as its own pod on a CPU spot node. Agent steps send the conversation to the
   gateway, and run the tools the model asks for inside their own pod.
4. After the last step that uses a model, its server is deleted and its GPU node goes away.
   A failed or stopped run deletes them too.
5. The run folder in S3 holds every output and each agent's full transcript.

A GPU is only up while its model is in use, so every run pays its cold start (a new node, the
server image, the weights) instead of paying for an idle GPU. Runs are occasional, so that's
the right trade.

### Permissions

A model server has no AWS permissions: it only turns input into output. A step's `role` goes to
its pod, where its tools run, so a model can only act through the tools its step lists, with
that step's role. Every role can write its own run folder; beyond that, a role has only what
its tools need. An agent reading untrusted text (a repo, a web page) can be steered by it, and
this bounds what that can do.

## How it fits the platform

| | Where |
|---|---|
| Running pipelines | Argo Workflows, a platform add-on. Each pipeline becomes a WorkflowTemplate in `k8s/`, generated from `pipelines/`; CI checks the generated files are current |
| Gateway | LiteLLM in this namespace, deployed by Argo CD from `k8s/`; its database on the platform's CloudNativePG |
| GPU nodes | A Karpenter GPU node pool in eks-platform: spot `g6`/`g6e`, tainted so only model servers land on them, with a hard limit of 1–2 GPUs |
| API keys | In AWS Secrets Manager, synced into the namespace by External Secrets, a platform add-on. Bedrock needs none: it uses the pod's role |
| AWS access | Pod Identity: roles named `self-hosted-ai-pod-*`, with this repo's permissions boundary |
| Budget | The tenant's quota, GPUs included, in eks-platform's `gitops/tenants/self-hosted-ai/` |
| Cleanup | cluster-down's existing sweep: GPU nodes are Karpenter's, so nothing new can be left behind |

## Layout

```
pipelines/<name>/   pipeline.yaml, prompts/, schemas/, the code its container steps run
models.yaml         every model: its type and where it runs
runner/             one image for llm, agent, tts, stt and image steps, and the agents' tools
model-servers/      images for models with no standard server
k8s/                what Argo CD deploys: the gateway, its Postgres, the WorkflowTemplates
infra/              Terragrunt: the bucket, the pod roles
```

## Why these pieces

- **Argo Workflows** runs each step as a pod with retries, fans out over lists, and runs exit
  steps on failure, which is what deletes model servers. Workflows are Kubernetes resources, so
  losing them with the cluster loses only history; outputs are in S3.
- **A gateway** keeps provider choice out of pipelines and gives one place for keys and cost.
- **Karpenter** already adds spot GPU nodes on demand and removes them when empty, so no
  separate GPU launcher is needed. If spot GPUs in one region prove too scarce, a launcher that
  finds them elsewhere (such as SkyPilot) could become one more backend in `models.yaml`.

## Roadmap

Each milestone is small and ends with something verified. Some are pull requests to
eks-platform (marked *platform*). API providers come first, so the platform works end to end
before it needs a GPU.

0. **Prerequisites.** Bedrock model access. GPU quota for spot and on-demand G instances in
   us-east-2 (requested). An AWS budget alarm for model and GPU spend.

1. **Onboard the tenant** (*platform*): `gitops/tenants/self-hosted-ai/`. Then this repo's AWS
   stack: the bucket (inputs, runs, weights) and a first pod role.

2. **Argo Workflows** (*platform*). Verified with a hand-written workflow that writes a file to
   a run folder in S3.

3. **The gateway** with Bedrock and one other provider, keys through External Secrets
   (*platform*). Verified by sending the same request through one model name to either
   provider, switching it in `models.yaml`.

4. **Pipelines.** The pipeline spec, the generator, and the runner with `llm` and `container`
   steps. Verified with a two-step pipeline.

5. **Agents.** Tools, a role per step, output checked against its schema. Verified with an
   adversarial review of one of the org's repos: one agent finds issues, a second disputes
   them, a third step writes the report.

6. **The podcast, on API providers.** Fan-out, `tts`, the mix step. An episode in S3.

7. **GPUs on the cluster** (*platform*). A GPU node pool and node class, the NVIDIA device
   plugin, GPU metrics. Verified with a Job that runs `nvidia-smi`: a node appears, the job
   runs, the node is gone minutes later.

8. **Self-hosted models.** vLLM and Kokoro servers started and stopped around the steps that
   use them, weights cached in S3. Measure the cold start. Move the podcast's models onto them
   and compare cost, speed and quality.

9. **More kinds.** `image` (the repo's own server), `stt` (Whisper).

10. **Schedules and cost.** CronWorkflows for pipelines that run on a schedule; cost per run
    from the gateway's records and the GPU minutes.

11. **Guardrails, throughout.** The GPU node pool's limit and the tenant's GPU quota cap spend;
    cluster-down stops running workflows before its sweep, as it does for everything else.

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
misconfigurations such as in the dev container's Dockerfile (Checkov).

`pre-commit install` adds the same secret check to every local commit.
