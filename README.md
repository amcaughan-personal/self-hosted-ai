# self-hosted-ai

Open AI models (LLMs, text-to-speech) run on AWS GPU instances that exist only while a job
runs. A job is a container or a script plus the GPU it needs; [SkyPilot](https://github.com/skypilot-org/skypilot)
finds capacity (spot first), runs it in this AWS account, writes the result to S3 and shuts
the machine down. Nothing runs, and nothing costs, between jobs except a small always-on
API server.

The first user is a pipeline that turns a court opinion into a podcast: an open-weight LLM
splits the opinion by author (majority, concurrences, dissents) and writes a script, an open
text-to-speech model voices each part, and the result lands in S3 as an MP3.

## Why SkyPilot, not a hand-built platform

AWS Batch and Step Functions could do the same: a compute environment that scales from zero,
job definitions, retries. SkyPilot already does it, well: it picks the cheapest instance type
and region with capacity, recovers jobs from spot interruptions, and runs from a short YAML
file per job. It's Apache-2.0 and runs entirely in our own account; we pay only for what it
launches. This repo is the setup around it: IAM, the API server, triggers, the model cache and
cost guardrails.

**Trade-off:** SkyPilot creates and deletes AWS resources itself, at run time, rather than
through Terraform. Its permissions are scoped down (see the roadmap) and everything it creates
is tagged and checked for leftovers.

## How it fits together

```
trigger (schedule, S3 upload, CLI)
  └─► SkyPilot API server (always on, small; holds the state: what's running, what ran)
        └─► managed job ─► GPU spot instance: setup, run, write to S3 ─► terminated
```

The API server is the one place that knows what exists. The `sky` CLI and the Python SDK are
thin clients that talk to it, so anything can start a job: a laptop, a scheduled Lambda, a
pipeline step. Without it, every short-lived client (a scheduled container, a CI job) would start
with empty state and not know about jobs or machines another client started.

## Roadmap

Each milestone is small and ends with something verified.

0. **Prerequisites**
   - GPU quota: new accounts often allow 0 vCPUs of G-type instances. Request on-demand and
     spot quota for G instances (L4 `g6`, L40S `g6e`) in us-east-2.
   - An AWS budget alarm for this repo's resources (tag `Repo`).
   - SkyPilot's IAM permissions, from its minimal-permissions guide, as a role in
     personal-infra with this repo's permissions boundary.

1. **Hello GPU.** `sky launch` a job that runs `nvidia-smi` on a spot L4 and writes the output to
   S3, then tears down. A cleanup check confirms nothing is left: no instances, volumes or
   security groups tagged as ours.

2. **Managed jobs.** The same job through `sky jobs launch`: retries, spot recovery (tested by
   interrupting an instance), the jobs controller stopping itself when idle. Measure what one
   run costs, cold start included.

3. **API server.** Deploy the SkyPilot API server once, always on: a small instance running its
   Docker image, with its state on a persistent volume, reachable only privately, with
   authentication. Point the CLI at it with `sky api login`.

4. **Triggers.** Start jobs without a laptop: EventBridge Scheduler (cron) or an S3 upload
   event runs a small Lambda that submits a managed job to the API server through the
   SkyPilot SDK. The Lambda only talks to the API server; the API server holds the AWS
   permissions.

5. **Model weights cache.** Weights live in an S3 bucket in this account, downloaded once from
   their source. Jobs stream them onto the GPU (vLLM supports this with the Run:ai Model
   Streamer) instead of downloading them every time. Measure the cold start before and after.

6. **First models.** An LLM job (vLLM serving an open-weight model sized for one GPU) and a
   text-to-speech job (Kokoro for single voices, Dia for dialogue). Compare a few candidate
   models on cost, speed and quality.

7. **The podcast pipeline.** Chain the steps through S3: opinion PDF → script (LLM) → audio per
   section (TTS) → mixed MP3 (ffmpeg, CPU). Each step is a separate job that is safe to retry.

8. **Guardrails, throughout.** Maximum spend, everything tagged by repo and job, and a scheduled
   check that nothing tagged as ours runs or exists unexpectedly.

Later, maybe: the EKS cluster ([eks-platform](https://github.com/amcaughan-personal/eks-platform))
as another place SkyPilot can run jobs (it supports Kubernetes), with a Karpenter GPU node
pool.

## Not goals

- Serving live, low-latency traffic: a model that must answer in seconds needs a warm endpoint,
  which is a different problem.
- Training models.
- Other clouds: SkyPilot supports them, this repo doesn't use them.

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
