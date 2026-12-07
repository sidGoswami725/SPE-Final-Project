#!/usr/bin/env python3
"""Verify the pinned Cricsheet snapshot against data/manifest.yaml and extract it.

Used by backend/Dockerfile so every image is built from exactly the data the model was trained and
evaluated on. Nothing is downloaded: the archive is a committed, checksum-pinned file.

Checks, in this order (any failure stops the build):
  1. archive SHA-256 == manifest `archive.checksum`
  2. contents checksum == manifest `contents.checksum`: SHA-256 over the sorted lines
     "<member name> <member sha256>\\n" (the method of ml/download_data.py)
  3. number of .json members == manifest `contents.json_files`
  4. no member path is absolute or contains ".."

Standard library only (the manifest is read with a minimal parser for its two flat sections).

Usage:
  python scripts/prepare_dataset.py --manifest data/manifest.yaml --archive-dir data/snapshots --out /data/ipl_json
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import zipfile
from pathlib import Path, PurePosixPath


def read_manifest(path: Path) -> dict[str, dict[str, str]]:
    """Return the `archive` and `contents` sections as {key: raw string value}."""
    sections: dict[str, dict[str, str]] = {}
    current = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            key = line.split(":", 1)[0].strip()
            current = key if key in ("archive", "contents") else None
            if current:
                sections[current] = {}
        elif current and line.startswith("  ") and not line.startswith("   ") and ":" in line:
            key, value = line.strip().split(":", 1)
            sections[current][key.strip()] = value.strip().strip("'\"")
    for name, keys in (("archive", ("path", "checksum")), ("contents", ("json_files", "checksum"))):
        missing = [k for k in keys if k not in sections.get(name, {})]
        if missing:
            sys.exit(f"manifest {path}: missing {name}.{', '.join(missing)}")
    return sections


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--archive-dir", required=True, type=Path,
                        help="directory holding the archive named by the manifest's archive.path")
    parser.add_argument("--out", required=True, type=Path, help="extraction directory (must not exist)")
    args = parser.parse_args()

    manifest = read_manifest(args.manifest)
    archive = args.archive_dir / PurePosixPath(manifest["archive"]["path"]).name
    if not archive.is_file():
        sys.exit(f"archive not found: {archive} (expected the file named by archive.path in {args.manifest})")

    actual = f"sha256:{sha256_file(archive)}"
    if actual != manifest["archive"]["checksum"]:
        sys.exit(f"archive checksum mismatch for {archive.name}:\n  expected {manifest['archive']['checksum']}\n"
                 f"  actual   {actual}")

    with zipfile.ZipFile(archive) as zf:
        members = sorted((m for m in zf.infolist() if not m.is_dir()), key=lambda m: m.filename)
        for m in members:
            p = PurePosixPath(m.filename)
            if p.is_absolute() or ".." in p.parts:
                sys.exit(f"unsafe path in archive: {m.filename!r}")
        lines = [f"{m.filename} {hashlib.sha256(zf.read(m)).hexdigest()}\n" for m in members]
        contents = "sha256:" + hashlib.sha256("".join(lines).encode()).hexdigest()
        n_json = sum(1 for m in members if m.filename.endswith(".json"))
        if contents != manifest["contents"]["checksum"]:
            sys.exit(f"archive contents checksum mismatch:\n  expected {manifest['contents']['checksum']}\n"
                     f"  actual   {contents}")
        if str(n_json) != manifest["contents"]["json_files"]:
            sys.exit(f"expected {manifest['contents']['json_files']} JSON files, found {n_json}")
        if args.out.exists():
            sys.exit(f"output directory already exists: {args.out}")
        tmp = args.out.with_name(args.out.name + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        zf.extractall(tmp, members=members)
    tmp.rename(args.out)
    print(f"verified {actual} ({archive.name}), contents {contents}; extracted {n_json} JSON files "
          f"and {len(members) - n_json} other files to {args.out}")


if __name__ == "__main__":
    main()
