#!/usr/bin/env bash
# Serve one model from this machine's NVIDIA GPU: vLLM in Docker, reachable from this machine only.
# Needs the NVIDIA Container Toolkit. gpu.sh runs this on a rented machine; on a machine of your
# own, run it yourself.
#
#   servers/vllm.sh up <model>    start it. The first time, it downloads the model
#   servers/vllm.sh down          stop it. The download stays in the Docker volume
#
#   gpt-oss-20b    24 GB GPU
#   qwen3.8-27b    48 GB GPU
#   qwen4-35b      48 GB GPU, and 64 GB of ordinary memory
#   z-image-turbo  48 GB GPU; makes images
#
# To use a copy from save_model.py instead of downloading: MODEL_DIR=<its folder>
set -euo pipefail

image=vllm/vllm-openai:v0.35.0@sha256:626d4b152473e627bf5e90e91e4e37a654e9e3701c27926e89acec55a6cc3c56
name=self-hosted-ai-vllm
context=128000 # tokens per request; models.yaml says the same

usage() {
  sed -n '2,14s/^# \{0,1\}//p' "$0"
  exit 2
}

up() { # <model>
  local model=$1 options source place=() start=() text=(--max-model-len "$context" --enable-auto-tool-choice)
  case "$model" in
    gpt-oss-20b) options=(--tool-call-parser openai) ;;
    qwen3.8-27b) options=(--tool-call-parser qwen3_coder --reasoning-parser qwen3 --language-model-only) ;;
    qwen4-35b)
      # vLLM's own build for this model, until a normal release supports it.
      image=vllm/vllm-openai:qwen4@sha256:63a160daa7b2c7eac713d2097c6d84d52d4ccf9a935788acdd610a563d39d286
      # Its tokenizer is code that comes with the model, at the version in saved-models.txt.
      options=(--trust-remote-code --tool-call-parser qwen4 --reasoning-parser qwen4 --language-model-only
        --kv-cache-dtype fp8)
      ;;
    z-image-turbo)
      # vLLM's sister project for models that make images and sound.
      image=vllm/vllm-omni:v0.34.0@sha256:9ebe23bf849e2cc2c0d474db6fbb964ca81ba0cee912b8c21b4bd38b5d1c0791
      start=(vllm serve) # unlike vLLM's image, this one doesn't by itself
      options=(--omni)
      text=()
      ;;
    *) usage ;;
  esac
  if [ -n "${MODEL_DIR:-}" ]; then
    place=(-v "$(realpath "$MODEL_DIR"):/model:ro")
    options=(/model "${options[@]}")
  else
    source=$(awk -v name="$model" '$1 == name { print $3 }' "$(dirname "$0")/saved-models.txt")
    options=("${source%@*}" --revision "${source#*@}" "${options[@]}")
  fi

  docker rm -f "$name" >/dev/null 2>&1 || true
  docker run -d --name "$name" --gpus all --ipc=host -p 127.0.0.1:8000:8000 \
    -e VLLM_NO_USAGE_STATS=1 -e HF_HUB_DISABLE_TELEMETRY=1 \
    -v "$name:/root/.cache/huggingface" "${place[@]}" "$image" \
    "${start[@]}" "${options[@]}" --served-model-name "$model" "${text[@]}" >/dev/null
  until curl -sf -o /dev/null http://localhost:8000/health; do
    if [ "$(docker inspect -f '{{.State.Running}}' "$name")" != true ]; then
      docker logs --tail 30 "$name"
      echo "vLLM stopped; its last output is above" >&2
      exit 1
    fi
    sleep 2
  done
  echo "vLLM is up: $model"
}

case "${1:-}" in
  up) [ $# -eq 2 ] || usage; up "$2" ;;
  down) docker rm -f "$name" ;;
  *) usage ;;
esac
