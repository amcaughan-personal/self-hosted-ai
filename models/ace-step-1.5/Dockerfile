# Our own server. This image is only for what's in it: PyTorch and Diffusers, in versions that work together.
FROM vllm/vllm-omni:v0.34.0@sha256:9ebe23bf849e2cc2c0d474db6fbb964ca81ba0cee912b8c21b4bd38b5d1c0791
COPY custom.py server.py /
USER vllm
HEALTHCHECK --start-period=30m CMD ["curl", "-sf", "http://localhost:8000/health"]
ENTRYPOINT ["python3", "/custom.py"]
