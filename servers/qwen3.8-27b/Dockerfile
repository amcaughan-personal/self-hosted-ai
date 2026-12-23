# checkov:skip=CKV_DOCKER_2:vllm.sh checks that it's healthy
# checkov:skip=CKV_DOCKER_3:The image is made to run as root; only this machine can reach it
FROM vllm/vllm-openai:v0.35.0@sha256:626d4b152473e627bf5e90e91e4e37a654e9e3701c27926e89acec55a6cc3c56
ENTRYPOINT [ \
    "vllm", "serve", \
    "--tool-call-parser", "qwen3_coder", \
    "--reasoning-parser", "qwen3", \
    "--language-model-only" ]
