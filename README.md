# self-hosted-ai

Open AI models (LLMs, text-to-speech) run as jobs on GPU nodes that exist only while a job
runs. It's a tenant of [eks-platform](https://github.com/amcaughan-personal/eks-platform):
[SkyPilot](https://github.com/skypilot-org/skypilot) runs in this team's namespace on the
shared EKS cluster, and sends each job to the cluster, where Karpenter adds a spot GPU node
for it and removes the node when the job ends. Results land in S3.

The first user is a pipeline that turns a court opinion into a podcast: an open-weight LLM
splits the opinion by author (majority, concurrences, dissents) and writes a script, an open
text-to-speech model voices each part, and the result lands in S3 as an MP3.

## Running it

Like everything on the platform, it runs whenever the cluster does:

```
cluster-up  →  sky jobs launch jobs/<job>.yaml        (or a schedule fires)
            →  Karpenter adds a GPU node → the job runs → output to S3 → node removed
cluster-down  (nightly, or right after)
```

For a one-off (voice one opinion), bring the cluster up, submit the job, and let the nightly
teardown take it down. Kept up (`KEEP_CLUSTER_UP`), it runs in perpetuity: schedules fire on
time and jobs can be submitted at any hour. Nothing but the outputs in S3 outlives a cluster:
SkyPilot's job history goes with it, as the platform's metrics do.

## Why SkyPilot

Kubernetes Jobs and Karpenter alone could run a container on a GPU node. SkyPilot adds the job
model on top: one short YAML per job (resources, setup, run), managed jobs that retry failures
and recover from spot interruptions, and a CLI and Python SDK for submitting and following
them. It's Apache-2.0; we pay only for the nodes the jobs use. If a job ever needs a GPU the
cluster can't provide, the same YAML can run on plain EC2.

Its API server holds the state (which jobs exist, which ran), and the `sky` CLI and SDK are thin
clients that talk to it, so jobs can be submitted from a laptop, a schedule or another job alike.

## How it fits the platform

| | Where |
|---|---|
| SkyPilot API server | This namespace, from its Helm chart, deployed by Argo CD from `k8s/` |
| Its database | Postgres from the platform's CloudNativePG operator |
| GPU nodes | A Karpenter GPU node pool in eks-platform: spot `g6`/`g6e`, tainted so only GPU jobs land on them, with a hard limit on what it can launch |
| Schedules | Kubernetes CronJobs in `k8s/`, each submitting a managed job: adding a schedule is a pull request |
| AWS access (S3) | Pod Identity: roles named `self-hosted-ai-pod-*`, with this repo's permissions boundary |
| Budget | The tenant's quota, GPUs included, set in eks-platform's `gitops/tenants/self-hosted-ai/` |
| Cleanup | cluster-down's existing sweep: GPU nodes are Karpenter's, so nothing new can be left behind |

## Roadmap

Each milestone is small and ends with something verified. Some are pull requests to
eks-platform (marked *platform*).

0. **Prerequisites.** GPU quota for spot and on-demand G instances (L4 `g6`, L40S `g6e`) in
   us-east-2: new accounts often allow none. An AWS budget alarm for GPU spend.

1. **GPUs on the cluster** (*platform*). A Karpenter GPU node pool and node class (an
   NVIDIA-ready image), the NVIDIA device plugin as an addon, GPU metrics in monitoring.
   Verified with a plain Kubernetes Job that runs `nvidia-smi`: a GPU node appears, the job
   runs, the node is gone five minutes later.

2. **Onboard the tenant** (*platform*). `gitops/tenants/self-hosted-ai/`: this repo, its budget
   (with a GPU count), its pod roles. Then this repo's AWS stack: an S3 bucket for inputs,
   outputs and model weights, and the pod role that reads and writes it.

3. **SkyPilot's API server** in the namespace, on CloudNativePG, configured to run jobs on the
   cluster in this namespace. Reached with `kubectl port-forward` and `sky api login`. Open
   question: which of the chart's cluster-wide pieces (its ingress controller, permissions)
   a tenant may install, and which belong to the platform.

4. **Managed jobs.** The `nvidia-smi` job through `sky jobs launch`: retries, recovery from a
   spot interruption (tested by interrupting the node), output to S3. Measure what a run costs,
   cold start included.

5. **Schedules.** A generic CronJob that submits a named job YAML to the API server. Verified
   with a schedule that runs the smoke-test job every hour while the cluster is up.

6. **Model weights cache.** Weights downloaded once into S3, then streamed onto the GPU by each
   job (vLLM supports this with the Run:ai Model Streamer). Measure the cold start before and
   after.

7. **First models.** An LLM job (vLLM serving an open-weight model sized for one GPU) and a
   text-to-speech job (Kokoro for single voices, Dia for dialogue). Compare a few candidates on
   cost, speed and quality.

8. **The podcast pipeline.** Chain the steps through S3: opinion PDF → script (LLM) → audio per
   section (TTS) → mixed MP3 (ffmpeg, CPU). Each step is a separate job, safe to retry.

9. **Guardrails, throughout.** The GPU node pool's limit and the tenant's GPU quota cap spend;
   cluster-down stops running jobs before its sweep, as it does for everything else.

## Not goals

- Serving live, low-latency traffic: a model that must answer in seconds needs a warm endpoint,
  which is a different problem.
- Training models.
- Keeping job history between clusters: outputs live in S3; everything else is rebuilt.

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
