"""Simulated Live API: watch a 2026 match unfold one entry at a time.

Unlike Historical Replay (`/api/matches/...`, seasons 2008-2025, whole timelines on request), Simulated Live
serves the 70 usable 2026 matches and reveals them progressively: nothing after the current position is
ever returned. Sessions are stateless: each response carries a signed cursor (`app.cursor`), and the next
request sends it back. Any replica that shares `SIMULATION_SECRET`, the model and the data can serve it.

| Method and path                                  | Request            | Result                          |
|--------------------------------------------------|--------------------|---------------------------------|
| `GET  /api/simulated-live/matches`               |                    | The 2026 matches, pre-match facts only |
| `POST /api/simulated-live/{id}/start`            |                    | A new session at position 0     |
| `POST /api/simulated-live/{id}/advance`          | `{"cursor": ...}`  | The next entry and a new cursor |
| `GET  /api/simulated-live/{id}/state?cursor=...` |                    | Every entry revealed so far     |

Errors: 400 bad or tampered cursor, or one for another match; 404 unknown match; 409 model or data changed
since the session started, or advancing a finished simulation; 410 session expired; 422 malformed request;
503 Simulated Live not configured (secret or data) or the model not loaded.
"""

from __future__ import annotations

import datetime
import logging
import secrets
import time
from dataclasses import asdict, dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path as PathParam, Query, Request

from ipl_core.match import Match
from ipl_core.model import BundleError

from app.config import Settings
from app.cursor import Cursor, CursorCodec, CursorInvalid, signing_key
from app.observability import log_prediction, match_fields
from app.schemas_live import (AdvanceRequest, LiveMatch, LiveMatchList, LiveResult, LiveScoreboard, LiveStateResponse,
                              LiveStepResponse)
from app.simulation import Frame, LiveStore, PositionOutOfRange, Predictor, frame, is_finished

log = logging.getLogger("ipl_backend")

MAX_TTL_SECONDS = 7 * 24 * 60 * 60

router = APIRouter(prefix="/api/simulated-live", tags=["simulated live"])

MatchId = Annotated[str, PathParam(pattern=r"^\d{1,12}$", description="Cricsheet match id")]
CursorParam = Annotated[str, Query(min_length=1, max_length=1024, description="Cursor from the last response")]


@dataclass(frozen=True)
class LiveRuntime:
    store: LiveStore
    codec: CursorCodec
    ttl_seconds: int


def load_live(settings: Settings) -> tuple[LiveRuntime | None, str | None]:
    """Validate the configuration and load the 2026 matches once at startup. Returns (runtime, error)."""
    if settings.simulated_live_data_dir is None:
        return None, "SIMULATED_LIVE_DATA_DIR is not configured"
    try:
        key = signing_key(settings.simulation_secret)
    except ValueError as exc:
        return None, str(exc)
    ttl = settings.simulation_ttl_seconds
    if isinstance(ttl, bool) or not isinstance(ttl, int) or not 0 < ttl <= MAX_TTL_SECONDS:
        return None, f"SIMULATION_TTL_SECONDS must be an integer from 1 to {MAX_TTL_SECONDS}"
    try:
        store = LiveStore.load(settings.simulated_live_data_dir)
    except Exception:   # bad data disables Simulated Live only, never the app or Historical Replay
        log.exception("simulated live: loading %s failed", settings.simulated_live_data_dir)
        return None, "simulated-live data could not be loaded (see server log)"   # no paths or internals
    if not store.matches:
        log.error("simulated live: no usable 2026 matches in %s", settings.simulated_live_data_dir)
        return None, "no usable 2026 matches in the simulated-live data directory"
    pinned = settings.simulated_live_dataset_sha256
    if pinned is not None and pinned != store.checksum:
        return None, f"simulated-live data checksum {store.checksum} differs from SIMULATED_LIVE_DATASET_SHA256"
    return LiveRuntime(store=store, codec=CursorCodec(key), ttl_seconds=ttl), None


# --------------------------------------------------------------------------------------------------
# Dependencies
# --------------------------------------------------------------------------------------------------

def get_live(request: Request) -> LiveRuntime:
    runtime = request.app.state.runtime
    if runtime.live is None:
        raise HTTPException(status_code=503, detail=f"simulated live unavailable: {runtime.live_error}")
    return runtime.live


LiveDep = Annotated[LiveRuntime, Depends(get_live)]


def get_live_match(match_id: MatchId, live: LiveDep) -> Match:
    match = live.store.matches.get(match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="match not found in the simulated-live set")
    return match


LiveMatchDep = Annotated[Match, Depends(get_live_match)]


def get_predictor(request: Request) -> Predictor:
    runtime = request.app.state.runtime
    if runtime.bundle is None:
        raise HTTPException(status_code=503, detail=f"model not loaded: {runtime.model_error}")
    return runtime.bundle


PredictorDep = Annotated[Predictor, Depends(get_predictor)]


def checked_cursor(token: str, match: Match, live: LiveRuntime, bundle: Predictor) -> Cursor:
    """The verified cursor, or the HTTP error the contract of this API gives for it."""
    try:
        cursor = live.codec.decode(token)
    except CursorInvalid as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if cursor.mid != match.match_id:
        raise HTTPException(status_code=400, detail="cursor belongs to a different match")
    if time.time() >= cursor.exp:
        raise HTTPException(status_code=410, detail="session expired; start a new session")
    if cursor.mv != bundle.version:
        raise HTTPException(status_code=409, detail="the model changed since this session started; start a new session")
    if cursor.ds != live.store.checksum:
        raise HTTPException(status_code=409, detail="the match data changed since this session started; start a new session")
    if cursor.pos > live.store.final_positions[match.match_id]:   # unreachable with a valid signature, same data
        raise HTTPException(status_code=400, detail="cursor position is outside this match")
    return cursor


# --------------------------------------------------------------------------------------------------
# Responses
# --------------------------------------------------------------------------------------------------

def _board(b) -> LiveScoreboard | None:
    return LiveScoreboard(**asdict(b)) if b is not None else None


def _session_fields(match: Match, f: Frame, cursor: Cursor, live: LiveRuntime) -> dict:
    return dict(
        session_id=cursor.sid, match_id=match.match_id, model_version=cursor.mv, teams=sorted(match.teams),
        position=f.position, status=f.status, cursor=live.codec.encode(cursor),
        expires_at=datetime.datetime.fromtimestamp(cursor.exp, tz=datetime.timezone.utc),
        scoreboard=_board(f.scoreboard), first_innings=_board(f.first_innings), target=f.target,
        win_probability=f.win_probability, probability_source=f.probability_source,
        result=LiveResult(**asdict(f.result)) if f.result else None)


def _frame(match: Match, position: int, bundle: Predictor, live: LiveRuntime, *, history: bool,
           prediction_type: str) -> Frame:
    """The frame at `position`; logs one `prediction` event (never the cursor or the session id)."""
    started = time.perf_counter()
    try:
        f = frame(match, position, bundle, history=history, last=live.store.final_positions[match.match_id])
    except PositionOutOfRange as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (BundleError, ValueError) as exc:
        log.exception("simulated live: frame %d of match %s could not be built", position, match.match_id)
        raise HTTPException(status_code=500, detail=f"simulation could not be built: {exc}") from exc
    log_prediction("prediction", prediction_type, model_version=bundle.version, started=started,
                   **match_fields(match), win_probability=f.win_probability)
    return f


# --------------------------------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------------------------------

@router.get("/matches", response_model=LiveMatchList)
def list_live_matches(live: LiveDep, request: Request) -> LiveMatchList:
    bundle = request.app.state.runtime.bundle
    matches = [LiveMatch(match_id=m.match_id, date=m.date, season=m.season, venue=m.venue, city=m.city,
                         teams=sorted(m.teams)) for m in live.store.matches.values()]
    return LiveMatchList(count=len(matches), model_version=bundle.version if bundle else None,
                         dataset_checksum=live.store.checksum, matches=matches)


@router.post("/{match_id}/start", response_model=LiveStepResponse)
def start(match: LiveMatchDep, bundle: PredictorDep, live: LiveDep) -> LiveStepResponse:
    cursor = Cursor(sid=secrets.token_hex(16), mid=match.match_id, pos=0, mv=bundle.version,
                    ds=live.store.checksum, exp=int(time.time()) + live.ttl_seconds)
    f = _frame(match, 0, bundle, live, history=False, prediction_type="simulated_live_start")
    return LiveStepResponse(**_session_fields(match, f, cursor, live), entry=None)


@router.post("/{match_id}/advance", response_model=LiveStepResponse)
def advance(body: AdvanceRequest, match: LiveMatchDep, bundle: PredictorDep, live: LiveDep) -> LiveStepResponse:
    cursor = checked_cursor(body.cursor, match, live, bundle)
    if is_finished(match, cursor.pos, live.store.final_positions[match.match_id]):
        raise HTTPException(status_code=409, detail="simulation finished; start a new session")
    nxt = cursor.advanced()
    f = _frame(match, nxt.pos, bundle, live, history=False, prediction_type="simulated_live_advance")
    return LiveStepResponse(**_session_fields(match, f, nxt, live), entry=f.entries[-1])


@router.get("/{match_id}/state", response_model=LiveStateResponse)
def state(cursor: CursorParam, match: LiveMatchDep, bundle: PredictorDep, live: LiveDep) -> LiveStateResponse:
    current = checked_cursor(cursor, match, live, bundle)
    f = _frame(match, current.pos, bundle, live, history=True, prediction_type="simulated_live_state")
    return LiveStateResponse(**_session_fields(match, f, current, live), entries=list(f.entries))
