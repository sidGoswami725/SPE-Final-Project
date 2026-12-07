"""The FastAPI application.

Run locally from the repository root:

    uvicorn app.main:app --app-dir backend --reload

At startup the champion model bundle is loaded once and every Cricsheet file in the replay data directory
is parsed once. If either fails, the app still starts so that `/health` can report the problem with a 503;
replay endpoints then answer 503 too.
"""

from __future__ import annotations

import logging
import math
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path as PathParam, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ipl_core import FEATURE_VERSION
from ipl_core.match import Match
from ipl_core.model import Bundle, BundleError, load_bundle, load_champion

from app.config import Settings
from app.matches import MatchStore
from app.replay import (ReplayFinished, ReplayNotStarted, ReplayRegistry, build_replay, chase_steps,
                        outcome_probability)
from app.schemas import (HealthResponse, MatchDetail, MatchList, MatchSummary, PredictRequest, PredictResponse,
                         ReplayResponse, ReplayStateResponse, ReplayTimeline, VersionResponse)
from app.simulated_live import LiveRuntime, load_live
from app.simulated_live import router as simulated_live_router

log = logging.getLogger("ipl_backend")

MatchId = Annotated[str, PathParam(pattern=r"^\d{1,12}$", description="Cricsheet match id (the file name)")]


@dataclass
class Runtime:
    """Everything loaded at startup, shared by all requests."""
    settings: Settings
    bundle: Bundle | None = None
    model_error: str | None = None
    store: MatchStore = field(default_factory=MatchStore)
    data_error: str | None = None
    replays: ReplayRegistry = field(default_factory=ReplayRegistry)
    live: LiveRuntime | None = None          # Simulated Live (app.simulated_live); None if unavailable
    live_error: str | None = None


def load_model(settings: Settings) -> Bundle:
    if settings.model_version is None:
        return load_champion(settings.model_dir)
    if Path(settings.model_version).name != settings.model_version:
        raise BundleError(f"MODEL_VERSION must be a bundle directory name, got {settings.model_version!r}")
    return load_bundle(settings.model_dir / settings.model_version)


def load_runtime(settings: Settings) -> Runtime:
    runtime = Runtime(settings=settings)
    try:
        runtime.bundle = load_model(settings)
        log.info("model_loaded model_version=%s feature_version=%s", runtime.bundle.version, FEATURE_VERSION)
    except BundleError as exc:
        runtime.model_error = str(exc)
        log.error("startup_error model: %s", exc)
    try:
        runtime.store = MatchStore.load(settings.replay_data_dir)
        log.info("matches_loaded served=%d skipped=%d", len(runtime.store.matches), len(runtime.store.skipped))
    except OSError as exc:
        runtime.data_error = str(exc)
        log.error("startup_error data: %s", exc)
    if not runtime.store.matches and runtime.data_error is None:
        runtime.data_error = f"no replayable matches in {settings.replay_data_dir}"
    runtime.live, runtime.live_error = load_live(settings)
    if runtime.live is not None:
        log.info("simulated_live_loaded matches=%d dataset=%s", len(runtime.live.store.matches),
                 runtime.live.store.checksum)
    else:
        log.warning("simulated_live_unavailable: %s", runtime.live_error)
    return runtime


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.runtime = load_runtime(settings or Settings.from_env())
        yield

    app = FastAPI(title="IPL Live Win Predictor API", version="1", lifespan=lifespan)
    app.add_exception_handler(RequestValidationError, validation_error)
    _add_routes(app)
    app.include_router(simulated_live_router)
    return app


async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI's own 422 format, except that echoed non-finite inputs (NaN, Infinity) become strings.

    FastAPI's default handler would fail to encode them as JSON and answer 500 instead of 422.
    """
    return JSONResponse(status_code=422, content={"detail": _json_safe(jsonable_encoder(exc.errors()))})


def _json_safe(value):
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    return value


def get_runtime(request: Request) -> Runtime:
    return request.app.state.runtime


RuntimeDep = Annotated[Runtime, Depends(get_runtime)]


def get_match(match_id: MatchId, runtime: RuntimeDep) -> Match:
    match = runtime.store.get(match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="match not found")
    return match


def get_bundle(runtime: RuntimeDep) -> Bundle:
    if runtime.bundle is None:
        raise HTTPException(status_code=503, detail=f"model not loaded: {runtime.model_error}")
    return runtime.bundle


MatchDep = Annotated[Match, Depends(get_match)]
BundleDep = Annotated[Bundle, Depends(get_bundle)]

NOT_FOUND = {404: {"description": "Unknown or non-replayable match, or no replay started"}}
CONFLICT = {409: {"description": "Replay not started, or already finished"}}
UNAVAILABLE = {503: {"description": "The model is not loaded"}}


def _add_routes(app: FastAPI) -> None:
    @app.get("/health", response_model=HealthResponse, responses={503: {"model": HealthResponse}})
    def health(runtime: RuntimeDep, response: Response) -> HealthResponse:
        ok = runtime.bundle is not None and runtime.data_error is None
        if not ok:
            response.status_code = 503
        return HealthResponse(
            status="ok" if ok else "unavailable", model_loaded=runtime.bundle is not None,
            model_version=runtime.bundle.version if runtime.bundle else None, feature_version=FEATURE_VERSION,
            model_error=runtime.model_error, matches_loaded=len(runtime.store.matches),
            data_error=runtime.data_error)

    @app.get("/version", response_model=VersionResponse)
    def version(runtime: RuntimeDep) -> VersionResponse:
        bundle = runtime.bundle
        return VersionResponse(
            git_commit=runtime.settings.git_commit, build_time=runtime.settings.build_time,
            model_version=bundle.version if bundle else None,
            feature_version=bundle.metadata["feature_version"] if bundle else FEATURE_VERSION)

    @app.post("/api/predict", response_model=PredictResponse, responses=UNAVAILABLE)
    def predict(features: PredictRequest, bundle: BundleDep) -> PredictResponse:
        outcome = features.outcome
        if outcome is not None:   # decided: exact probability, the model is never called
            probability = outcome_probability(outcome)
        else:
            [probability] = bundle.predict_proba(features.model_dump())
        return PredictResponse(win_probability=probability, model_version=bundle.version,
                               feature_version=bundle.metadata["feature_version"], terminal=outcome is not None,
                               outcome=outcome)

    @app.get("/api/matches", response_model=MatchList)
    def list_matches(runtime: RuntimeDep,
                     season: Annotated[int | None, Query(ge=2008, le=2100)] = None,
                     team: Annotated[str | None, Query(min_length=1, max_length=100)] = None) -> MatchList:
        found = runtime.store.search(season=season, team=team)
        return MatchList(count=len(found), matches=[MatchSummary.of(m) for m in found])

    @app.get("/api/matches/{match_id}", response_model=MatchDetail, responses=NOT_FOUND)
    def match_detail(match: MatchDep) -> MatchDetail:
        return MatchDetail.of(match)

    @app.get("/api/matches/{match_id}/replay", response_model=ReplayTimeline, responses=NOT_FOUND | UNAVAILABLE)
    def replay_timeline(match: MatchDep, bundle: BundleDep) -> ReplayTimeline:
        try:
            steps = chase_steps(match, bundle)
        except (BundleError, ValueError) as exc:
            log.exception("replay timeline could not be built for match %s", match.match_id)
            raise HTTPException(status_code=500, detail=f"replay could not be built: {exc}") from exc
        return ReplayTimeline.of(match, bundle.version, steps)

    @app.post("/api/matches/{match_id}/replay/start", response_model=ReplayResponse,
              responses=NOT_FOUND | UNAVAILABLE)
    def replay_start(match: MatchDep, bundle: BundleDep, runtime: RuntimeDep) -> ReplayResponse:
        try:
            replay = build_replay(match, bundle)
        except (BundleError, ValueError) as exc:
            log.exception("replay could not be built for match %s", match.match_id)
            raise HTTPException(status_code=500, detail=f"replay could not be built: {exc}") from exc
        return ReplayResponse.of(runtime.replays.start(replay))

    @app.post("/api/matches/{match_id}/replay/next", response_model=ReplayResponse,
              responses=NOT_FOUND | CONFLICT)
    def replay_next(match: MatchDep, runtime: RuntimeDep) -> ReplayResponse:
        try:
            return ReplayResponse.of(runtime.replays.advance(match.match_id))
        except ReplayNotStarted:
            raise HTTPException(status_code=409, detail="replay not started; POST .../replay/start first")
        except ReplayFinished:
            raise HTTPException(status_code=409, detail="replay finished; POST .../replay/start to restart")

    @app.get("/api/matches/{match_id}/replay/state", response_model=ReplayStateResponse, responses=NOT_FOUND)
    def replay_state(match: MatchDep, runtime: RuntimeDep) -> ReplayStateResponse:
        try:
            return ReplayStateResponse.of(runtime.replays.get(match.match_id))
        except ReplayNotStarted:
            raise HTTPException(status_code=404, detail="replay not started")


app = create_app()
