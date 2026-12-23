# vLLM's sister project, for models that make images and sound.
FROM vllm/vllm-omni:v0.34.0@sha256:9ebe23bf849e2cc2c0d474db6fbb964ca81ba0cee912b8c21b4bd38b5d1c0791
# It's three parts, used in turn, which don't all fit on the GPU: only the one in use is there. The
# others wait in memory, and what doesn't fit there goes to disk. Memory that's pinned can't, and the
# server pins it even when told not to (pin_memory below), because PyTorch does that for a non-blocking
# copy. So make the copy a blocking one. The grep fails the build if a new version has changed the line.
USER root
RUN file=$(python3 -c "import importlib.util as u; print(u.find_spec('vllm_omni').submodule_search_locations[0])")/diffusion/offloader/sequential_backend.py \
    && sed -i 's/non_blocking = not self.use_hsdp and/non_blocking = self.pin_memory and not self.use_hsdp and/' "$file" \
    && grep -q 'non_blocking = self.pin_memory and' "$file"
USER vllm
HEALTHCHECK --start-period=60m CMD ["curl", "-sf", "http://localhost:8000/health"]
ENTRYPOINT ["vllm", "serve"]
# Starting includes the download, and takes longer than the 10 minutes it's allowed by default.
CMD [ \
    "--omni", "--vae-use-tiling", "--enforce-eager", \
    "--init-timeout", "3600", "--stage-init-timeout", "3600", \
    "--diffusion-offload-config", \
    "{\"mode\": \"module\", \"components\": [\"dit\", \"text_encoder\"], \"pin_memory\": false}" ]
