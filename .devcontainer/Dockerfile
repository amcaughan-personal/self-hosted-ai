# This repo's dev container: the shared base image (Ubuntu, AWS CLI, mise; built in
# amcaughan-personal/dev-environment) plus the tools in .tool-versions, installed by mise.
# checkov:skip=CKV_DOCKER_2:Development environment, not a long-running service
FROM ghcr.io/amcaughan-personal/devcontainer-base:latest@sha256:a5e3d7ce76d0756e62383c61befd12afbab3738ddce5480bb4bdb85b9ab67b8b

COPY --chown=dev .tool-versions /tmp/tool-versions/.tool-versions
RUN cd /tmp/tool-versions && mise install && mise reshim
