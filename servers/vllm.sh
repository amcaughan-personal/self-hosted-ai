#!/usr/bin/env bash
# Serve one model from this machine's NVIDIA GPU, in Docker, reachable from this machine only.
# Needs the NVIDIA Container Toolkit. `ai ec2` runs this on a rented machine, and `ai local` on this one.
#
#   servers/vllm.sh up <model>    build its Dockerfile and start it. The first time, it downloads the model
#   servers/vllm.sh down          stop it. The download stays in the Docker volume
#
# models/<model>/ says how to run each: model.toml, and a Dockerfile for its server.
# `sources` in config.toml says where to look for its files. To use one folder: MODEL_DIR=<folder>
set -euo pipefail

name=self-hosted-ai-vllm
port=${PORT:-8000}

usage() {
  sed -n '2,10s/^# \{0,1\}//p' "$0"
  exit 2
}

say() { echo "${SAY:-}$*"; }

is_saved_as() { [[ $(head -3 <<<"$2") == *"\"$1\""* ]]; } # <source> <the SAVED.json of a copy>

# Sets `at`, what to tell vLLM to load, and `place`, the folder that needs, from the first of `sources`
# that has this version. A rented machine sets COPY_TO: where to copy it from S3.
find_model() { # <model>
  local where folder listing
  at=("${source%@*}" --revision "${source#*@}")
  [ -z "${MODEL_DIR:-}" ] || { use_folder "$MODEL_DIR"; return; }
  for where in "${sources[@]}"; do
    case "$where" in
      hugging-face)
        if curl -sf --max-time 20 -o /dev/null "https://huggingface.co/api/models/${source%@*}/revision/${source#*@}"; then
          say "downloading the server and the model, then loading the model"
          return
        fi
        ;;
      s3://*)
        [ -n "${COPY_TO:-}" ] || continue
        listing=$(aws s3 cp "$where/$1/SAVED.json" - 2>/dev/null) || listing=""
        if is_saved_as "$source" "$listing"; then
          say "copying the model from $where"
          if aws s3 sync --only-show-errors "$where/$1" "$COPY_TO"; then
            use_folder "$COPY_TO"
            return
          fi
        fi
        ;;
      *)
        folder=${where/#\~/$HOME}/$1
        if [ -f "$folder/SAVED.json" ] && is_saved_as "$source" "$(<"$folder/SAVED.json")"; then
          use_folder "$folder"
          return
        fi
        ;;
    esac
    say "not in $where, so looking further"
  done
  [[ " ${sources[*]} " == *" hugging-face "* ]] || { say "FAILED: no place in config.toml has $source" >&2; exit 1; }
  say "no place has it, so trying what was downloaded before"
}

use_folder() {
  place=(-v "$(realpath "$1"):/model:ro")
  at=(/model)
  say "downloading the server, then loading the model from $1"
}

up() { # <model>
  local model=$1 serving source="" files="" sources=() options=() place=() usual=() at folder
  # What to run comes from models/. A rented machine doesn't have that, so `ai ec2` sends the answer.
  if [ -n "${SERVING:-}" ]; then serving=$(cat "$SERVING"); else serving=$(ai serving "$model"); fi
  eval "$serving"
  find_model "$model"
  folder=$(mktemp -d)
  base64 -d <<<"$files" | tar -xz -C "$folder"
  docker build -t "$name:$model" "$folder"
  rm -r "$folder"
  # vLLM wants the model first, so it goes between the image's command and its usual options (CMD).
  mapfile -t usual < <(docker image inspect -f '{{range .Config.Cmd}}{{println .}}{{end}}' "$name:$model" | grep .)
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker run -d --name "$name" --gpus all --ipc=host -p "127.0.0.1:$port:8000" \
    -e VLLM_NO_USAGE_STATS=1 -e HF_HUB_DISABLE_TELEMETRY=1 \
    -v "$name:/home/vllm/.cache" "${place[@]}" "$name:$model" \
    "${at[@]}" "${usual[@]}" "${options[@]}" >/dev/null
  until curl -sf -o /dev/null "http://localhost:$port/health"; do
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
