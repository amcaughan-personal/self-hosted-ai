# The runner image: `ai run-task <task folder> --model <name> --workspace <s3://... | folder>`.
# Built from the repo root, so the connector (connect/), the models (config.toml, models/) and the
# smoke-test task are baked in next to the runner. Workflow images build FROM this one and add their tasks.
# checkov:skip=CKV_DOCKER_2:A batch task, not a service: Kubernetes tracks it by its exit code
FROM python:3.14-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604

COPY --from=ghcr.io/astral-sh/uv:0.13.8@sha256:5cc1805e2426484abca4ad46ea783bab281fdb225fd82d8ce6d66a81254bac85 /uv /bin/uv

WORKDIR /app
COPY runner/pyproject.toml runner/uv.lock runner/.python-version runner/
COPY connect/pyproject.toml connect/uv.lock connect/.python-version connect/
RUN uv sync --project runner --frozen --no-dev --no-install-project \
  && uv sync --project connect --frozen --no-dev --no-install-project
COPY runner/src runner/src
COPY connect/src connect/src
RUN uv sync --project runner --frozen --no-dev && uv sync --project connect --frozen --no-dev
COPY config.toml ./
COPY models ./models
COPY tasks ./tasks

RUN useradd --uid 10001 --no-create-home runner
USER 10001

ENV PATH="/app/connect/.venv/bin:/app/runner/.venv/bin:$PATH" PYTHONUNBUFFERED=1
ENTRYPOINT ["ai", "run-task"]
