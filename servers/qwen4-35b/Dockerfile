# vLLM's own build for this model, until a normal release supports it.
FROM vllm/vllm-openai:qwen4@sha256:63a160daa7b2c7eac713d2097c6d84d52d4ccf9a935788acdd610a563d39d286
# --trust-remote-code: its tokenizer is code that comes with it, at the version in models.yaml.
USER vllm
HEALTHCHECK --start-period=30m CMD ["curl", "-sf", "http://localhost:8000/health"]
ENTRYPOINT ["vllm", "serve"]
CMD [ \
    "--trust-remote-code", \
    "--tool-call-parser", "qwen4", \
    "--reasoning-parser", "qwen4", \
    "--language-model-only", \
    "--kv-cache-dtype", "fp8" ]
