# syntax=docker/dockerfile:1
#
# Backend image for the IPL Live Win Predictor.
#
# Targets:
#   test     — runtime deps + test deps + tests; its default command runs pytest
#              and writes a JUnit report to /reports (used by Jenkins).
#   runtime  — runtime deps + application code only, runs as a non-root user.
#
# Build examples (from the backend/ directory):
#   docker build --target test    -t ipl-backend-test .
#   docker build --target runtime -t ipl-backend --build-arg GIT_COMMIT=$(git rev-parse HEAD) .

ARG PYTHON_IMAGE=python:3.11.18-slim

# ---------------------------------------------------------------------------
# deps: shared layer with pinned runtime dependencies (cached until
# requirements.txt changes)
# ---------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS deps

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# ---------------------------------------------------------------------------
# test: adds test-only dependencies and the test suite
# ---------------------------------------------------------------------------
FROM deps AS test

COPY requirements-dev.txt .
RUN pip install -r requirements-dev.txt

COPY pytest.ini .
COPY app ./app
COPY tests ./tests

CMD ["pytest", "--junitxml=/reports/backend-junit.xml"]

# ---------------------------------------------------------------------------
# runtime: the image that is pushed and deployed
# ---------------------------------------------------------------------------
FROM deps AS runtime

ARG GIT_COMMIT=unknown
ARG BUILD_TIME=unknown

LABEL org.opencontainers.image.title="ipl-backend" \
      org.opencontainers.image.source="https://github.com/sidGoswami725/SPE-Final-Project" \
      org.opencontainers.image.revision="${GIT_COMMIT}" \
      org.opencontainers.image.created="${BUILD_TIME}"

ENV GIT_COMMIT=${GIT_COMMIT} \
    BUILD_TIME=${BUILD_TIME}

# Unprivileged system user; application files stay root-owned (read-only for it)
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin appuser

COPY app ./app

USER 10001
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
