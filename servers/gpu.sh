#!/usr/bin/env bash
# Serve one model from this machine's NVIDIA GPU, in Docker, reachable from this machine only.
# Needs the NVIDIA Container Toolkit. `ai ec2` runs this on a rented machine, and `ai local` on this one.
#
#   servers/gpu.sh up <model>    start it. The first time, it gets the model and its server
#   servers/gpu.sh down          stop it. The download stays in the Docker volume
#
# models/<model>/ says how to run each: model.toml, and a Dockerfile for its server. That's vLLM, or anything
# that starts and answers the same way (custom.py).
# Saved copies are used if a storage in config.toml has them. To use a model in a folder: MODEL_DIR=<folder>
set -euo pipefail

name=self-hosted-ai-gpu
port=${PORT:-8000}
# shellcheck source=servers/storage.sh
. "$(dirname "$0")/storage.sh"

usage() {
  sed -n '2,11s/^# \{0,1\}//p' "$0"
  exit 2
}

up() { # <model>
  local model=$1 image=self-hosted-ai:$1 serving source="" storages=() options=() place=() usual=() at folder
  # What to run comes from models/. A rented machine doesn't have that, so `ai ec2` sends the answer.
  if [ -n "${SERVING:-}" ]; then serving=$(cat "$SERVING"); else serving=$(ai serving "$model"); fi
  eval "$serving"
  folder=${MODEL_DIR:-}
  if [ -n "$folder" ] || find_model "$model"; then
    place=(-v "$(realpath "$folder"):/model:ro")
    at=(/model)
  else
    at=("${source%@*}" --revision "${source#*@}")
  fi
  get_server "$model" "$image"
  if [ -n "$folder" ]; then say "loading the model"; else say "downloading the model, then loading it"; fi
  # The model comes first, so it goes between the image's command and its usual options (CMD).
  mapfile -t usual < <(docker image inspect -f '{{range .Config.Cmd}}{{println .}}{{end}}' "$image" | grep .)
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker run -d --name "$name" --gpus all --ipc=host -p "127.0.0.1:$port:8000" \
    -e VLLM_NO_USAGE_STATS=1 -e HF_HUB_DISABLE_TELEMETRY=1 \
    -v "$name:/home/vllm/.cache" "${place[@]}" "$image" \
    "${at[@]}" "${usual[@]}" "${options[@]}" >/dev/null
  until curl -sf -o /dev/null "http://localhost:$port/health"; do
    if [ "$(docker inspect -f '{{.State.Running}}' "$name")" != true ]; then
      docker logs --tail 30 "$name"
      echo "It stopped; its last output is above" >&2
      exit 1
    fi
    sleep 2
  done
  echo "It's up: $model"
}

case "${1:-}" in
  up) [ $# -eq 2 ] || usage; up "$2" ;;
  down) docker rm -f "$name" ;;
  *) usage ;;
esac
