#!/usr/bin/env bash
# Run a model whose Dockerfile is its whole server, reachable from this machine only. It needs nothing
# but Docker, so it's for small models that don't need a GPU. `ai local` runs this.
#
#   servers/container.sh up <model>    build its Dockerfile, which gets the model too, and start it
#   servers/container.sh down          stop it. What was built is kept
#
# The server has to answer on port 8000: /health when it's ready, and /v1/models with the model's name.
# The Dockerfile is given that NAME, and the SOURCE in the model's model.toml.
set -euo pipefail

name=self-hosted-ai-container

up() { # <model>
  local model=$1 serving source="" files="" folder
  serving=$(ai serving "$model")
  eval "$serving"
  folder=$(mktemp -d)
  base64 -d <<<"$files" | tar -xz -C "$folder"
  docker build -t "$name:$model" --build-arg NAME="$model" --build-arg SOURCE="$source" "$folder"
  rm -r "$folder"
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker run -d --name "$name" -p "127.0.0.1:${PORT:-11434}:8000" "$name:$model" >/dev/null
  until curl -sf -o /dev/null "http://localhost:${PORT:-11434}/health"; do
    if [ "$(docker inspect -f '{{.State.Running}}' "$name")" != true ]; then
      docker logs --tail 30 "$name"
      echo "It stopped; its last output is above" >&2
      exit 1
    fi
    sleep 1
  done
  echo "It's up: $model"
}

case "${1:-}" in
  up) up "${2:?which model?}" ;;
  down) docker rm -f "$name" ;;
  *) sed -n '2,10s/^# \{0,1\}//p' "$0"; exit 2 ;;
esac
