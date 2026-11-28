"""FastAPI entrypoint for the IPL Live Win Predictor backend.

Phase 1 scaffold: only operational endpoints exist so the CI/CD pipeline has a
real, testable component to build. Prediction endpoints are added once the
shared feature library and a trained model are available.
"""

import os

from fastapi import FastAPI

SERVICE_NAME = "ipl-backend"

app = FastAPI(
    title="IPL Live Win Predictor API",
    description="Ball-by-ball win-probability service for IPL matches.",
)


@app.get("/health")
def health() -> dict:
    """Liveness/readiness check used by Docker, Kubernetes and CI smoke tests."""
    return {"status": "ok"}


@app.get("/version")
def version() -> dict:
    """Identify exactly which build is running.

    GIT_COMMIT and BUILD_TIME are baked into the image at build time by the CI
    pipeline. They are read per request so they always reflect the container's
    environment (and so tests can override them).
    """
    return {
        "service": SERVICE_NAME,
        "git_commit": os.getenv("GIT_COMMIT", "unknown"),
        "build_time": os.getenv("BUILD_TIME", "unknown"),
    }
