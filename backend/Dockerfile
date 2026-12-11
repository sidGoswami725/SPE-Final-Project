# syntax=docker/dockerfile:1
#
# Backend image for the IPL Live Win Predictor (FastAPI + ipl_core + champion model + Cricsheet data).
# Build context: the REPOSITORY ROOT (the image needs ipl_core/, models/ and data/), e.g.
#   docker build -f backend/Dockerfile --target runtime -t ipl-backend:local .
#
# Targets:
#   runtime  the deployable image: app, champion bundle, verified dataset; runs as a non-root user
#   test     runtime dependencies + test tooling + all Python test suites (ipl_core, backend, ml);
#            its default command runs them and writes a JUnit report to /reports
#
# Python 3.12.16 is the version the champion model was trained with (models/*/metadata.json).

ARG PYTHON_IMAGE=python:3.12.16-slim

FROM ${PYTHON_IMAGE} AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore
WORKDIR /app

# ---------------------------------------------------------------------------------------------------
# deps: FastAPI, Uvicorn and ipl_core with the exact ML runtime the model bundle requires
# (load_bundle refuses any other numpy / pandas / scikit-learn / joblib version).
# ---------------------------------------------------------------------------------------------------
FROM base AS deps
COPY ipl_core/ ipl_core/
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt \
 && rm -rf ipl_core

# ---------------------------------------------------------------------------------------------------
# dataset: the pinned Cricsheet snapshot, verified against data/manifest.yaml, then extracted.
# Nothing is downloaded at build time.
# ---------------------------------------------------------------------------------------------------
FROM base AS dataset
COPY scripts/prepare_dataset.py /build/prepare_dataset.py
COPY data/manifest.yaml /build/manifest.yaml
COPY data/snapshots/ /build/snapshots/
RUN python -I /build/prepare_dataset.py --manifest /build/manifest.yaml \
        --archive-dir /build/snapshots --out /data/ipl_json

# ---------------------------------------------------------------------------------------------------
# test: all Python suites. The real snapshot is placed at data/raw/ipl_json, so the tests marked
# "snapshot" (skipped elsewhere) also run against the full dataset.
# ---------------------------------------------------------------------------------------------------
FROM deps AS test
COPY ipl_core/ ipl_core/
COPY backend/requirements-dev.txt backend/requirements-dev.txt
RUN pip install -r backend/requirements-dev.txt "./ipl_core[ml,dev]"
COPY backend/ backend/
COPY ml/ ml/
COPY models/ models/
COPY data/manifest.yaml data/manifest.yaml
COPY data/fixtures/ data/fixtures/
# The frozen 2023 quality-gate evaluation set (ml/quality_gate.py; Jenkins "Quality gate" stage).
COPY data/eval/ data/eval/
COPY --from=dataset /data/ipl_json data/raw/ipl_json
# The repository layout the tests expect: the archive at its manifest path (snapshot tests) and
# .gitignore (a guard test checks that ml/reports stays tracked).
COPY data/snapshots/ data/raw/
COPY .gitignore .gitignore
CMD ["pytest", "-q", "-p", "no:cacheprovider", "ipl_core/tests", "backend/tests", "ml/tests", \
     "--junitxml=/reports/python-junit.xml"]

# ---------------------------------------------------------------------------------------------------
# runtime: the deployable image
# ---------------------------------------------------------------------------------------------------
FROM deps AS runtime

ARG GIT_COMMIT=""
ARG BUILD_TIME=""
# Checksum of the 2026 Simulated Live files in the pinned snapshot. The backend refuses Simulated
# Live if the packaged files ever differ (sessions would otherwise break across replicas).
ARG SIMULATED_LIVE_DATASET_SHA256=sha256:f542bfd6ad0e59168073701f66344e38299645d4c778a4116f9bc6f2c212cc59

LABEL org.opencontainers.image.title="ipl-backend" \
      org.opencontainers.image.description="IPL Live Win Predictor API: Historical Replay and Simulated Live" \
      org.opencontainers.image.source="https://github.com/sidGoswami725/SPE-Final-Project" \
      org.opencontainers.image.revision="${GIT_COMMIT}" \
      org.opencontainers.image.created="${BUILD_TIME}"

# Paths are explicit (the code's defaults assume a repository checkout). No secret is set here:
# SIMULATION_SECRET must be supplied at run time (Compose, Kubernetes Secret, later Vault).
ENV MODEL_DIR=/app/models \
    REPLAY_DATA_DIR=/app/data/ipl_json \
    SIMULATED_LIVE_DATA_DIR=/app/data/ipl_json \
    SIMULATED_LIVE_DATASET_SHA256=${SIMULATED_LIVE_DATASET_SHA256} \
    GIT_COMMIT=${GIT_COMMIT} \
    BUILD_TIME=${BUILD_TIME}

RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin appuser

COPY backend/app/ backend/app/
COPY models/ models/
COPY --from=dataset /data/ipl_json data/ipl_json

USER 10001
EXPOSE 8000

# One worker: the model and the parsed matches are loaded once per process (~2 s per data set).
# Scale with replicas, not workers. Simulated Live is stateless (signed cursors), so replicas are safe.
CMD ["uvicorn", "app.main:app", "--app-dir", "/app/backend", "--host", "0.0.0.0", "--port", "8000"]
