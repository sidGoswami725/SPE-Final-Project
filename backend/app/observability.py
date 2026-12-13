"""Structured logging for ELK (docs/contracts.md, section 6).

Every log line is one JSON object on stdout (`LOG_FORMAT=json`, the default) or a readable text line
(`LOG_FORMAT=text`, local development). Common fields: `ts` (UTC, milliseconds), `level`, `service`, `instance`
(pod name), `git_commit`, `logger`, `event`, `message`.

| `event`          | When                                               | Fields besides the common ones |
|------------------|----------------------------------------------------|--------------------------------|
| `http_request`   | every request, except successful `/health` and `/version` (probes) | `method`, `route`, `path`, `status`, `latency_ms`, `request_id`, `model_version` |
| `prediction`     | `POST /api/predict`; Simulated Live start, advance, state | `prediction_type`, `match_id`, `teams`, `venue`, `model_version`, `win_probability`, `latency_ms`, `request_id` |
| `replay_served`  | a whole replay computed in one request (`GET .../replay`, `POST .../replay/start`) | `prediction_type`, `match_id`, `teams`, `venue`, `model_version`, `n_timeline_entries`, `latency_ms`, `request_id` |
| `model_loaded`, `matches_loaded`, `simulated_live_loaded`, `simulated_live_unavailable`, `startup_error` | startup | see `app.main.load_runtime` |
| `log`            | any other message                                  | `error_type`, `stack_trace` with an exception |

A replay is one `replay_served` event, not one event per ball. `latency_ms` of `http_request` is the whole
request; that of `prediction` / `replay_served` is the model work inside the endpoint.

Never logged: query strings (the Simulated Live cursor of `GET .../state` is a query parameter), request and
response bodies (the cursor of `POST .../advance`), headers (`Authorization`, `Cookie`), the session id and any
secret. `path` is logged only for requests that matched a route, at most 200 characters. Team and venue names
sent to `POST /api/predict` are free text: they are logged only if they are names of the loaded matches,
otherwise as `"other"`. `request_id` is the `X-Request-ID` header set by Nginx if it looks like an id, else a
new UUID; it links the `http_request` line to the `prediction` line of the same request.
"""

from __future__ import annotations

import contextvars
import datetime
import json
import logging
import math
import os
import re
import socket
import sys
import time
import uuid
from collections.abc import Iterable
from typing import Any

SERVICE = "ipl-backend"
LOGGER_NAME = "ipl_backend"
QUIET_PATHS = frozenset({"/health", "/version"})   # Kubernetes probes; logged only when they fail
MAX_PATH_LENGTH = 200
OTHER = "other"
_HANDLER_NAME = "ipl-backend-structured"
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

log = logging.getLogger(LOGGER_NAME)
request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)


# --------------------------------------------------------------------------------------------------
# Formatting and configuration
# --------------------------------------------------------------------------------------------------

def _finite(value: Any) -> Any:
    """NaN and infinities become null, so every line is valid JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    return value


class JsonFormatter(logging.Formatter):
    """One JSON object per record; event fields come from `extra={"event": ..., "fields": {...}}`."""

    def __init__(self, static: dict[str, Any]):
        super().__init__()
        self.static = static

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.datetime.fromtimestamp(record.created, tz=datetime.timezone.utc)
        line: dict[str, Any] = {"ts": ts.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                                "level": record.levelname, **self.static, "logger": record.name,
                                "event": getattr(record, "event", None) or "log", "message": record.getMessage()}
        for key, value in (getattr(record, "fields", None) or {}).items():
            line.setdefault(key, value)       # never overrides the common fields
        if record.exc_info:
            line["error_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
            line["stack_trace"] = self.formatException(record.exc_info)
        return json.dumps(_finite(line), default=str, allow_nan=False)


class TextFormatter(logging.Formatter):
    """Readable lines for local development: time, level, logger, message, then the event fields."""

    def format(self, record: logging.LogRecord) -> str:
        text = f"{self.formatTime(record)} {record.levelname:<7} {record.name}: {record.getMessage()}"
        fields = getattr(record, "fields", None) or {}
        if fields:
            text += " | " + " ".join(f"{k}={v}" for k, v in fields.items())
        if record.exc_info:
            text += "\n" + self.formatException(record.exc_info)
        return text


def instance_name() -> str:
    """The pod name in Kubernetes (HOSTNAME), otherwise the host name."""
    return os.environ.get("HOSTNAME") or socket.gethostname()


def configure_logging(log_format: str = "json", git_commit: str | None = None) -> None:
    """Send the app's and uvicorn's logs to stdout in `log_format`; INFO and above. Safe to call repeatedly.

    uvicorn's access log is switched off: it would log query strings (Simulated Live cursors). The
    `http_request` event replaces it.
    """
    if log_format == "text":
        formatter: logging.Formatter = TextFormatter()
    else:
        formatter = JsonFormatter({"service": SERVICE, "instance": instance_name(), "git_commit": git_commit})
    handler = logging.StreamHandler(sys.stdout)
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(formatter)

    app_logger = logging.getLogger(LOGGER_NAME)
    app_logger.handlers = [h for h in app_logger.handlers if h.get_name() != _HANDLER_NAME] + [handler]
    app_logger.setLevel(logging.INFO)
    # Propagation stays on: the root logger has no handler under uvicorn (no duplicate lines), and tools that
    # attach one there (pytest's caplog) still see the records.

    # uvicorn's server messages (uvicorn.error propagates to "uvicorn"): this handler replaces uvicorn's own
    # text handler, so the stream stays one format.
    server_logger = logging.getLogger("uvicorn")
    server_logger.handlers = [handler]
    server_logger.propagate = False
    logging.getLogger("uvicorn.access").disabled = True

    if log_format not in ("json", "text"):
        log_event("log_format_invalid", "LOG_FORMAT must be json or text; using json", logging.WARNING)


def log_event(event: str, message: str, level: int = logging.INFO, *, exc_info: Any = None, **fields: Any) -> None:
    log.log(level, message, exc_info=exc_info, extra={"event": event, "fields": fields})


# --------------------------------------------------------------------------------------------------
# Request events
# --------------------------------------------------------------------------------------------------

def _request_id(scope: dict) -> str:
    for name, value in scope.get("headers") or ():
        if name == b"x-request-id":
            candidate = value.decode("latin-1")
            if _REQUEST_ID.match(candidate):
                return candidate
            break
    return str(uuid.uuid4())


class RequestLogMiddleware:
    """ASGI middleware: one `http_request` event per request, with its duration and request id."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = _request_id(scope)
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status = 500

        async def send_with_status(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_with_status)
        except Exception:
            status = 500
            raise
        finally:
            request_id_var.reset(token)
            _log_request(scope, status, (time.perf_counter() - started) * 1000, request_id)


def _log_request(scope: dict, status: int, latency_ms: float, request_id: str) -> None:
    path = scope.get("path") or ""        # the ASGI path never contains the query string
    if path in QUIET_PATHS and status < 400:
        return
    route = getattr(scope.get("route"), "path", None)     # the template, e.g. /api/matches/{match_id}/replay
    runtime = getattr(getattr(scope.get("app"), "state", None), "runtime", None)
    bundle = getattr(runtime, "bundle", None)
    method = scope.get("method")
    log_event("http_request", f"{method} {route or '(no route)'} {status}",
              logging.ERROR if status >= 500 else logging.INFO,
              method=method, route=route, path=path[:MAX_PATH_LENGTH] if route else None, status=status,
              latency_ms=round(latency_ms, 2), request_id=request_id,
              model_version=getattr(bundle, "version", None))


# --------------------------------------------------------------------------------------------------
# Prediction events
# --------------------------------------------------------------------------------------------------

def match_fields(match) -> dict[str, Any]:
    """Identifying fields of a served match (names from the data, not from the request)."""
    return {"match_id": match.match_id, "teams": sorted(match.teams), "venue": match.venue}


def known_or_other(name: str, known: Iterable[str]) -> str:
    """A free-text name from a request: itself if it is a known name, otherwise "other"."""
    return name if name in known else OTHER


def log_prediction(event: str, prediction_type: str, *, model_version: str | None, started: float,
                   **fields: Any) -> None:
    """A `prediction` or `replay_served` event; `started` is the time.perf_counter() before the model work."""
    log_event(event, f"{event} {prediction_type}", prediction_type=prediction_type, **fields,
              model_version=model_version, latency_ms=round((time.perf_counter() - started) * 1000, 2),
              request_id=request_id_var.get())
