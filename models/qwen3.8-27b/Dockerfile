FROM vllm/vllm-openai:v0.36.0@sha256:690e6f539ad5745f0637f6eb0aff180733778e80c3a15fbed66952b131456aa2
USER vllm
HEALTHCHECK --start-period=30m CMD ["curl", "-sf", "http://localhost:8000/health"]
ENTRYPOINT ["vllm", "serve"]
CMD [ \
    "--tool-call-parser", "qwen3_coder", \
    "--reasoning-parser", "qwen3", \
    "--language-model-only" ]
