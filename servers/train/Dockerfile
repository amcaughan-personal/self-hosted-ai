# Trains LoRAs, for every model with [train] in its model.toml: AI Toolkit, which can train most kinds. MIT.
FROM ostris/aitoolkit:0.14.6@sha256:512c1c8a983e521038c15025f50d0c102f9c1208d6b456587c1e20f82ec048c1
COPY custom.py server.py /
# Where gpu.sh keeps downloads.
RUN install -d -o ubuntu /home/vllm/.cache /home/vllm/.cache/huggingface
ENV HF_HOME=/home/vllm/.cache/huggingface
WORKDIR /app/ai-toolkit
USER ubuntu
HEALTHCHECK --start-period=30m CMD ["curl", "-sf", "http://localhost:8000/health"]
ENTRYPOINT ["python3", "/custom.py"]
