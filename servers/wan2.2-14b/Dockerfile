# vLLM's sister project, for models that make images and sound.
FROM vllm/vllm-omni:v0.34.0@sha256:9ebe23bf849e2cc2c0d474db6fbb964ca81ba0cee912b8c21b4bd38b5d1c0791
USER vllm
HEALTHCHECK --start-period=30m CMD ["curl", "-sf", "http://localhost:8000/health"]
ENTRYPOINT ["vllm", "serve"]
# It's three parts, used in turn, which don't all fit on the GPU: only the one in use is there. The
# others wait in memory, which must not be pinned, so that some of it can be on disk.
CMD [ \
    "--omni", "--vae-use-tiling", "--enforce-eager", \
    "--diffusion-offload-config", \
    "{\"mode\": \"module\", \"components\": [\"dit\", \"text_encoder\"], \"pin_memory\": false}" ]
