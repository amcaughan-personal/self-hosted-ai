# vLLM's sister project, for models that make images and sound.
FROM vllm/vllm-omni:v0.34.0@sha256:9ebe23bf849e2cc2c0d474db6fbb964ca81ba0cee912b8c21b4bd38b5d1c0791
# So that `ai image --lora` can send it LoRAs.
COPY incoming.py /opt/ai/
ENV PYTHONPATH=/opt/ai
USER vllm
HEALTHCHECK --start-period=30m CMD ["curl", "-sf", "http://localhost:8000/health"]
ENTRYPOINT ["vllm", "serve"]
CMD ["--omni", "--middleware", "incoming.Incoming"]
