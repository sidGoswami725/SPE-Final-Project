"""Read the recorded Cricsheet snapshot named in data/manifest.yaml (shared by the ml/ scripts)."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPO_ROOT / "data" / "manifest.yaml"


def load_manifest(path: Path = MANIFEST_PATH) -> dict:
    return yaml.safe_load(path.read_text())


def read_matches(manifest: dict, repo_root: Path = REPO_ROOT) -> list[tuple[str, dict]]:
    """Verify the archive against the manifest and return (match_id, json) pairs read from it, by file name."""
    archive = repo_root / manifest["archive"]["path"]
    if not archive.is_file():
        raise SystemExit(f"{archive} not found; run `python ml/download_data.py` first")
    actual = "sha256:" + hashlib.sha256(archive.read_bytes()).hexdigest()
    if actual != manifest["archive"]["checksum"]:
        raise SystemExit(f"{archive} does not match the manifest checksum; run ml/download_data.py")
    with zipfile.ZipFile(archive) as zf:
        names = sorted(n for n in zf.namelist() if n.endswith(".json"))
        return [(Path(n).stem, json.loads(zf.read(n))) for n in names]
