FROM vllm/vllm-openai:v0.35.0@sha256:626d4b152473e627bf5e90e91e4e37a654e9e3701c27926e89acec55a6cc3c56
USER vllm
HEALTHCHECK --start-period=30m CMD ["curl", "-sf", "http://localhost:8000/health"]
ENTRYPOINT ["vllm", "serve"]
CMD [ \
    "--tool-call-parser", "qwen3_coder", \
    "--reasoning-parser", "qwen3", \
    "--language-model-only" ]
