# vLLM's sister project, for models that make images and sound.
# checkov:skip=CKV_DOCKER_2:vllm.sh checks that it's healthy
# checkov:skip=CKV_DOCKER_3:The image is made to run as root; only this machine can reach it
FROM vllm/vllm-omni:v0.34.0@sha256:9ebe23bf849e2cc2c0d474db6fbb964ca81ba0cee912b8c21b4bd38b5d1c0791
# The image leaves out the makers' own code. The date fixes the versions of what that needs.
RUN uv pip install --system --no-deps voxcpm==2.0.3 \
  && uv pip install --system --exclude-newer 2026-12-15 librosa wetext
ENTRYPOINT ["vllm", "serve", "--omni"]
