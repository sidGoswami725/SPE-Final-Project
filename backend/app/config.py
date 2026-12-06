"""Backend settings, read once from the environment (docs/contracts.md, section 5).

| Variable          | Default (local development)           | Meaning                                         |
|-------------------|---------------------------------------|-------------------------------------------------|
| `MODEL_DIR`       | `<repo>/models`                       | Bundles and `champion.json`                     |
| `MODEL_VERSION`   | unset: the bundle named by the champion | Pin one bundle directory by name                |
| `REPLAY_DATA_DIR` | `<repo>/data/raw/ipl_json`            | Cricsheet JSON files, one match per file        |
| `GIT_COMMIT`      | unset: reported as null               | Baked into the image by the build (`/version`)  |
| `BUILD_TIME`      | unset: reported as null               | Baked into the image by the build (`/version`)  |

Container images set these explicitly (the contract's defaults are `/app/models` and `/app/data/replay`).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    model_dir: Path
    replay_data_dir: Path
    model_version: str | None = None
    git_commit: str | None = None
    build_time: str | None = None

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            model_dir=Path(os.environ.get("MODEL_DIR", REPO_ROOT / "models")),
            replay_data_dir=Path(os.environ.get("REPLAY_DATA_DIR", REPO_ROOT / "data" / "raw" / "ipl_json")),
            model_version=os.environ.get("MODEL_VERSION") or None,
            git_commit=os.environ.get("GIT_COMMIT") or None,
            build_time=os.environ.get("BUILD_TIME") or None,
        )
