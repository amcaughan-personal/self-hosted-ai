#!/usr/bin/env bash
# gpt-oss-20b on this machine's NVIDIA GPU: vLLM in Docker, reachable from this machine only.
# Needs 24 GB of GPU memory and the NVIDIA Container Toolkit. gpu.sh runs this on a rented machine;
# on a machine of your own, run it yourself.
#
#   servers/vllm.sh up      start it, and download the model (13 GB) the first time
#   servers/vllm.sh down    stop it; the downloaded model stays in the Docker volume
set -euo pipefail

image=vllm/vllm-openai:v0.35.0@sha256:626d4b152473e627bf5e90e91e4e37a654e9e3701c27926e89acec55a6cc3c56
model=openai/gpt-oss-20b
revision=6cee5e81ee83917806bbde320786a8fb61efebee
name=self-hosted-ai-vllm
context=32768 # tokens per request; models.yaml says the same. More needs more GPU memory.

case "${1:-}" in
  up)
    docker rm -f "$name" >/dev/null 2>&1 || true
    docker run -d --name "$name" --gpus all --ipc=host -p 127.0.0.1:8000:8000 \
      -e VLLM_NO_USAGE_STATS=1 -e HF_HUB_DISABLE_TELEMETRY=1 \
      -v "$name:/root/.cache/huggingface" "$image" \
      "$model" --revision "$revision" --served-model-name gpt-oss-20b --max-model-len "$context" \
      --enable-auto-tool-choice --tool-call-parser openai >/dev/null
    until curl -sf -o /dev/null http://localhost:8000/health; do
      if [ "$(docker inspect -f '{{.State.Running}}' "$name")" != true ]; then
        docker logs --tail 30 "$name"
        echo "vLLM stopped; its last output is above" >&2
        exit 1
      fi
      sleep 2
    done
    echo "vLLM is up: ai opencode --model gpt-oss-20b --on gpu"
    ;;
  down) docker rm -f "$name" ;;
  *) sed -n '2,7s/^# \{0,1\}//p' "$0"; exit 2 ;;
esac
