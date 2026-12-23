#!/usr/bin/env bash
# The `local` backend: Ollama in Docker, reachable from this machine only.
#
# `ai start --on local` runs this, for a model that has a smaller copy there.
#
#   servers/ollama.sh up <copy> <model>  start it, and download the copy the first time. It answers to
#                                        the model's own name, as everywhere else
#   servers/ollama.sh down               stop it; downloaded models stay in the Docker volume
set -euo pipefail

image=ollama/ollama:0.40.22@sha256:d7edb5650ebf7affccf385e66c64dd65c73bb4d49b8d56f9d1250f5873ffcc06
name=self-hosted-ai-ollama
context=32768 # tokens per request; config.toml says the same. More needs more memory.

case "${1:-}" in
  up)
    copy=${2:?which copy, such as gpt-oss:20b?} model=${3:?which model is it?}
    docker rm -f "$name" >/dev/null 2>&1 || true
    docker run -d --name "$name" -p "127.0.0.1:${PORT:-11434}:11434" -e OLLAMA_CONTEXT_LENGTH="$context" \
      -v "$name:/root/.ollama" "$image" >/dev/null
    until docker exec "$name" ollama list >/dev/null 2>&1; do sleep 1; done
    docker exec "$name" ollama show "$copy" >/dev/null 2>&1 || docker exec "$name" ollama pull "$copy"
    docker exec "$name" ollama cp "$copy" "$model"
    echo "Ollama is up: $model"
    ;;
  down) docker rm -f "$name" ;;
  *) sed -n '2,8s/^# \{0,1\}//p' "$0"; exit 2 ;;
esac
