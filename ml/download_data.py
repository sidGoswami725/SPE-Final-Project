"""Download, verify and extract the Cricsheet IPL JSON snapshot described by data/manifest.yaml.

Usage (from the repository root):

    python ml/download_data.py            # reproduce: verify the local archive against the manifest
                                          # (download it if missing), then extract it
    python ml/download_data.py --record   # take a NEW snapshot of the current upstream archive and
                                          # rewrite data/manifest.yaml (deliberate dataset update only)

Cricsheet replaces its archive in place, so a re-download only reproduces the snapshot while upstream is
unchanged. If the checksum differs, this script stops instead of silently using different data.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPO_ROOT / "data" / "manifest.yaml"
RAW_DIR = REPO_ROOT / "data" / "raw"
SOURCE_URL = "https://cricsheet.org/downloads/ipl_json.zip"
USER_AGENT = "ipl-core-data-fetch/1"
MANIFEST_VERSION = 1


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, dest: Path) -> dict[str, str | None]:
    """Download url to dest atomically; return the provenance-relevant response headers."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=120) as response, tmp.open("wb") as out:
        shutil.copyfileobj(response, out)
        headers = {
            "last_modified": response.headers.get("Last-Modified"),
            "etag": response.headers.get("ETag"),
            "content_length": response.headers.get("Content-Length"),
        }
    if headers["content_length"] is not None and int(headers["content_length"]) != tmp.stat().st_size:
        tmp.unlink()
        raise RuntimeError("download truncated: size does not match Content-Length")
    os.replace(tmp, dest)
    return headers


def archive_members(archive: Path) -> list[zipfile.ZipInfo]:
    """Return regular-file members, rejecting unsafe paths (absolute or containing '..')."""
    with zipfile.ZipFile(archive) as zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
    for m in members:
        p = PurePosixPath(m.filename)
        if p.is_absolute() or ".." in p.parts:
            raise RuntimeError(f"unsafe path in archive: {m.filename!r}")
    return members


def contents_digest(archive: Path) -> tuple[str, int, list[str]]:
    """Order-independent digest of the archive's files: sha256 over sorted 'name sha256' lines.

    Unlike the archive checksum, it does not depend on zip packaging details.
    Returns (digest, number of .json files, names of non-JSON files).
    """
    lines, n_json, others = [], 0, []
    with zipfile.ZipFile(archive) as zf:
        for m in sorted(archive_members(archive), key=lambda m: m.filename):
            lines.append(f"{m.filename} {hashlib.sha256(zf.read(m)).hexdigest()}\n")
            if m.filename.endswith(".json"):
                n_json += 1
            else:
                others.append(m.filename)
    return hashlib.sha256("".join(lines).encode()).hexdigest(), n_json, others


def extract(archive: Path, dest: Path) -> None:
    """Extract into a fresh directory (replacing any previous extraction of this snapshot)."""
    archive_members(archive)  # path safety check
    tmp = dest.with_name(dest.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(archive) as zf:
        zf.extractall(tmp)
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(tmp, dest)


def record() -> None:
    """Download the current upstream archive as a new snapshot and write the manifest."""
    retrieved_at = datetime.now(timezone.utc).replace(microsecond=0)
    archive = RAW_DIR / f"ipl_json-{retrieved_at:%Y%m%d}.zip"
    print(f"Downloading {SOURCE_URL} -> {archive.relative_to(REPO_ROOT)}")
    headers = download(SOURCE_URL, archive)
    digest, n_json, others = contents_digest(archive)
    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "dataset": "cricsheet ipl_json",
        "source": {
            "url": SOURCE_URL,
            "publisher": "Cricsheet (https://cricsheet.org)",
            "license": "Open Data Commons Attribution License (ODC-BY 1.0)",
            "http_last_modified": headers["last_modified"],
            "http_etag": headers["etag"],
        },
        "retrieved_at": retrieved_at.isoformat().replace("+00:00", "Z"),
        "retrieved_with": "ml/download_data.py --record",
        "archive": {
            "path": archive.relative_to(REPO_ROOT).as_posix(),
            "size_bytes": archive.stat().st_size,
            "checksum": f"sha256:{sha256_file(archive)}",
        },
        "contents": {
            "extract_dir": "data/raw/ipl_json",
            "json_files": n_json,
            "other_files": others,
            "checksum": f"sha256:{digest}",
            "checksum_method": "sha256 over sorted lines '<member name> <member sha256>\\n'",
        },
    }
    header = (
        "# Cricsheet IPL snapshot used for training. Written by `python ml/download_data.py --record`.\n"
        "# Reproduce with `python ml/download_data.py`. The archive itself is NOT committed (data/raw/ is\n"
        "# gitignored); `archive.checksum` is the dataset checksum recorded in model bundle metadata.\n"
    )
    MANIFEST_PATH.write_text(header + yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    extract(archive, REPO_ROOT / manifest["contents"]["extract_dir"])
    print(f"Recorded snapshot: {manifest['archive']['checksum']} ({n_json} JSON files)")


def reproduce() -> None:
    """Verify (downloading if needed) the snapshot named in the manifest, then extract it."""
    if not MANIFEST_PATH.exists():
        sys.exit(f"{MANIFEST_PATH.relative_to(REPO_ROOT)} not found; run with --record to create a snapshot")
    manifest = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))
    archive = REPO_ROOT / manifest["archive"]["path"]
    expected = manifest["archive"]["checksum"]
    if not archive.exists():
        print(f"{archive.relative_to(REPO_ROOT)} missing; downloading {manifest['source']['url']}")
        download(manifest["source"]["url"], archive)
    actual = f"sha256:{sha256_file(archive)}"
    if actual != expected:
        sys.exit(
            f"Checksum mismatch for {archive.relative_to(REPO_ROOT)}:\n  expected {expected}\n  actual   {actual}\n"
            "Upstream Cricsheet data has changed (or the file is corrupt). Restore the original archive from a\n"
            "backup, or take a new snapshot deliberately with --record."
        )
    digest, n_json, _ = contents_digest(archive)
    if f"sha256:{digest}" != manifest["contents"]["checksum"] or n_json != manifest["contents"]["json_files"]:
        sys.exit("Archive contents do not match the manifest")
    extract(archive, REPO_ROOT / manifest["contents"]["extract_dir"])
    print(f"Verified {expected} and extracted {n_json} JSON files to {manifest['contents']['extract_dir']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--record", action="store_true", help="take a new snapshot and rewrite the manifest")
    args = parser.parse_args()
    record() if args.record else reproduce()


if __name__ == "__main__":
    main()
