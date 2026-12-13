"""Backend settings, read once from the environment (docs/contracts.md, section 5).

| Variable          | Default (local development)           | Meaning                                         |
|-------------------|---------------------------------------|-------------------------------------------------|
| `MODEL_DIR`       | `<repo>/models`                       | Bundles and `champion.json`                     |
| `MODEL_VERSION`   | unset: the bundle named by the champion | Pin one bundle directory by name                |
| `REPLAY_DATA_DIR` | `<repo>/data/raw/ipl_json`            | Cricsheet JSON files, one match per file        |
| `GIT_COMMIT`      | unset: reported as null               | Baked into the image by the build (`/version`)  |
| `BUILD_TIME`      | unset: reported as null               | Baked into the image by the build (`/version`)  |
| `LOG_FORMAT`      | `json`                                | `json` (one object per line, for ELK) or `text` (local development); `app.observability` |

Simulated Live (`app.simulated_live`):

| Variable                        | Default                     | Meaning                                       |
|---------------------------------|-----------------------------|-----------------------------------------------|
| `SIMULATED_LIVE_DATA_DIR`       | unset: Simulated Live answers 503 | Cricsheet files; the usable 2026 matches are served. Explicit on purpose (e.g. `data/raw/ipl_json`) |
| `SIMULATION_SECRET`             | unset: Simulated Live answers 503 | HMAC-SHA256 key for session cursors, at least 32 characters, the same on every replica |
| `SIMULATION_TTL_SECONDS`        | `21600` (6 hours)           | Lifetime of a session, fixed when it starts   |
| `SIMULATED_LIVE_DATASET_SHA256` | unset: not pinned           | If set, the 2026 data must have this checksum |

Container images set these explicitly (the contract's defaults are `/app/models` and `/app/data/replay`).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SIMULATION_TTL_SECONDS = 6 * 60 * 60


@dataclass(frozen=True)
class Settings:
    model_dir: Path
    replay_data_dir: Path
    model_version: str | None = None
    git_commit: str | None = None
    build_time: str | None = None
    log_format: str = "json"
    # Simulated Live. Without a data directory it is disabled (its endpoints answer 503).
    simulated_live_data_dir: Path | None = None
    simulation_secret: str | None = field(default=None, repr=False)   # never logged or shown
    simulation_ttl_seconds: int | str = DEFAULT_SIMULATION_TTL_SECONDS  # a str here is invalid input, reported at startup
    simulated_live_dataset_sha256: str | None = None

    @classmethod
    def from_env(cls) -> Settings:
        ttl = os.environ.get("SIMULATION_TTL_SECONDS") or str(DEFAULT_SIMULATION_TTL_SECONDS)
        return cls(
            model_dir=Path(os.environ.get("MODEL_DIR", REPO_ROOT / "models")),
            replay_data_dir=Path(os.environ.get("REPLAY_DATA_DIR", REPO_ROOT / "data" / "raw" / "ipl_json")),
            model_version=os.environ.get("MODEL_VERSION") or None,
            git_commit=os.environ.get("GIT_COMMIT") or None,
            build_time=os.environ.get("BUILD_TIME") or None,
            log_format=(os.environ.get("LOG_FORMAT") or "json").strip().lower(),
            simulated_live_data_dir=Path(os.environ["SIMULATED_LIVE_DATA_DIR"])
            if os.environ.get("SIMULATED_LIVE_DATA_DIR") else None,
            simulation_secret=os.environ.get("SIMULATION_SECRET") or None,
            simulation_ttl_seconds=int(ttl) if ttl.strip().isdigit() else ttl,
            simulated_live_dataset_sha256=os.environ.get("SIMULATED_LIVE_DATASET_SHA256") or None,
        )
