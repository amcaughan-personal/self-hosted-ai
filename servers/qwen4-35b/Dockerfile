# vLLM's own build for this model, until a normal release supports it.
# checkov:skip=CKV_DOCKER_2:vllm.sh checks that it's healthy
# checkov:skip=CKV_DOCKER_3:The image is made to run as root; only this machine can reach it
FROM vllm/vllm-openai:qwen4@sha256:63a160daa7b2c7eac713d2097c6d84d52d4ccf9a935788acdd610a563d39d286
# --trust-remote-code: its tokenizer is code that comes with it, at the version in models.yaml.
ENTRYPOINT [ \
    "vllm", "serve", \
    "--trust-remote-code", \
    "--tool-call-parser", "qwen4", \
    "--reasoning-parser", "qwen4", \
    "--language-model-only", \
    "--kv-cache-dtype", "fp8" ]
