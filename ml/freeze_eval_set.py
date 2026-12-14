"""Freeze a registered quality-gate evaluation set data/eval/<name>/ (run once per set).

Usage (from the repository root):

    python ml/freeze_eval_set.py [--name validation-v1]            # create data/eval/<name>/
    python ml/freeze_eval_set.py [--name validation-v1] --verify   # rebuild in a temporary directory; byte-identical or exit 1

Sets (quality_gate.EVAL_SETS): validation-v1 is the 2023 season (the validation split); validation-v2 is the 2024
and 2025 seasons (docs/contracts.md amendment A11, between-season retraining). The 2026 hold-out is never frozen.

Reads the recorded Cricsheet snapshot (data/manifest.yaml; archive checksum verified), selects every match of
the set's seasons and copies the original bytes unchanged. Writes:

- `<match_id>.json`: the original Cricsheet files;
- `manifest.json`: source checksums, per-file SHA-256, the set checksum, usable/undecided/excluded counts as
  the installed ipl_core decides them, and the purpose statement;
- `README.md`: purpose and the Cricsheet ODC-BY attribution.

The output has no timestamps, so the same snapshot always gives the same bytes. The script refuses to write
into an existing set: the set is never modified, and a new set gets a new name. The gate pins each set's checksum
(quality_gate.EVAL_SETS).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

from ipl_core.parse import parse_match
from ipl_core.splits import HOLDOUT, SPLIT_SEASONS, VALIDATION, split_for_season

import quality_gate as G
from snapshot import REPO_ROOT, load_manifest

README = """# Frozen quality-gate evaluation set `{name}`

{purpose}

- **Contents:** the {matches} original Cricsheet match files of the {seasons} IPL {season_word}, copied byte for byte
  from the recorded snapshot (`data/manifest.yaml`, archive `{archive_checksum}`). {usable} matches are
  usable; the others are excluded by the contract's rules (counts in `manifest.json`).
- **Integrity:** `manifest.json` lists every file's SHA-256 and the set checksum (SHA-256 over sorted lines
  `<file> <sha256>`). `ml/quality_gate.py` pins the set checksum and verifies every file before scoring.
- **Never modified.** A new evaluation set gets a new directory name (`docs/contracts.md`, section 7).
- Written by `ml/freeze_eval_set.py`; `python ml/freeze_eval_set.py --verify` rebuilds it and checks it is
  byte-identical.

## Licence

Contains information from [Cricsheet](https://cricsheet.org/) which is made available under the
[ODC Attribution License](https://opendatacommons.org/licenses/by/1-0/) (ODC-BY 1.0). The files are
unmodified copies.
"""


def snapshot_files(manifest: dict, repo_root: Path) -> list[tuple[str, bytes]]:
    """(member name, original bytes) of every JSON file in the verified snapshot archive."""
    archive = repo_root / manifest["archive"]["path"]
    if not archive.is_file():
        raise SystemExit(f"{archive} not found; restore the recorded snapshot first (data/README.md)")
    if "sha256:" + hashlib.sha256(archive.read_bytes()).hexdigest() != manifest["archive"]["checksum"]:
        raise SystemExit(f"{archive} does not match the checksum in data/manifest.yaml; stopping")
    with zipfile.ZipFile(archive) as zf:
        return [(Path(n).name, zf.read(n)) for n in sorted(zf.namelist()) if n.endswith(".json")]


def build(manifest: dict, out: Path, repo_root: Path = REPO_ROOT, name: str = G.EVAL_SET_NAME) -> dict:
    """Write the registered set `name` into the empty directory `out`; return its manifest."""
    if name not in G.EVAL_SETS:
        raise SystemExit(f"{name!r} is not a registered evaluation set ({sorted(G.EVAL_SETS)}); stopping")
    spec = G.EVAL_SETS[name]
    seasons = list(spec.seasons)
    if name == "validation-v1":
        first, last = SPLIT_SEASONS[VALIDATION]
        if seasons != list(range(first, last + 1)):
            raise SystemExit(f"the validation split is {list(range(first, last + 1))}, {name} evaluates {seasons}; stopping")
    if any(split_for_season(s) == HOLDOUT for s in seasons):
        raise SystemExit(f"{name} includes a hold-out season {seasons}; the 2026 hold-out is never frozen; stopping")
    selected, matches = {}, []
    for member, data in snapshot_files(manifest, repo_root):
        m = parse_match(json.loads(data), Path(member).stem)
        if m.season in seasons:
            selected[member] = data
            matches.append(m)
    if not selected:
        raise SystemExit(f"no {seasons} matches in the snapshot; stopping")
    hashes = {}
    for member, data in selected.items():
        (out / member).write_bytes(data)
        hashes[member] = G.sha256_hex(data)
    counts = G.summarise(matches)
    record = {
        "eval_set": name,
        "seasons": seasons,
        "purpose": spec.purpose,
        "source": {"dataset": manifest["dataset"], "archive": manifest["archive"]["path"],
                   "archive_checksum": manifest["archive"]["checksum"],
                   "contents_checksum": manifest["contents"]["checksum"],
                   "license": manifest["source"]["license"]},
        "counts": counts,
        "states": int(len(G.state_rows(matches))),
        "set_checksum": G.set_checksum(hashes),
        "set_checksum_method": "sha256 over sorted lines '<file> <sha256>\\n'",
        "files": {member: f"sha256:{h}" for member, h in sorted(hashes.items())},
        "created_with": "ml/freeze_eval_set.py",
    }
    (out / G.MANIFEST_FILE).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    (out / G.README_FILE).write_text(README.format(
        name=name, purpose=spec.purpose, matches=counts["matches"], seasons=", ".join(map(str, seasons)),
        season_word="season" if len(seasons) == 1 else "seasons",
        archive_checksum=manifest["archive"]["checksum"], usable=counts["usable"]), encoding="utf-8")
    return record


def freeze(target: Path, manifest: dict, repo_root: Path = REPO_ROOT) -> dict:
    """Build in a temporary sibling directory, then rename: a failure leaves no partial set."""
    if target.exists():
        raise SystemExit(f"{target} already exists; the frozen set is never modified (a new set needs a new name)")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{target.name}-", dir=target.parent))
    try:
        record = build(manifest, tmp, repo_root, target.name)
        os.chmod(tmp, 0o755)   # mkdtemp creates 0700
        os.rename(tmp, target)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return record


def verify(target: Path, manifest: dict, repo_root: Path = REPO_ROOT) -> list[str]:
    """Rebuild into a temporary directory; return the files that differ from `target` (empty: identical)."""
    with tempfile.TemporaryDirectory() as tmp:
        build(manifest, Path(tmp), repo_root, target.name)
        names = sorted({p.name for p in Path(tmp).iterdir()} | {p.name for p in target.iterdir()})
        return [n for n in names
                if not ((Path(tmp) / n).is_file() and (target / n).is_file()
                        and (Path(tmp) / n).read_bytes() == (target / n).read_bytes())]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", choices=sorted(G.EVAL_SETS), default=G.DEFAULT_EVAL_SET,
                        help=f"registered evaluation set (default {G.DEFAULT_EVAL_SET})")
    parser.add_argument("--verify", action="store_true", help="check the existing set is reproduced byte for byte")
    args = parser.parse_args(argv)
    manifest = load_manifest()
    target = G.EVAL_SETS[args.name].path
    if args.verify:
        differ = verify(target, manifest)
        if differ:
            print(f"{target} differs from a rebuild: {differ[:10]}")
            return 1
        print(f"{target.relative_to(REPO_ROOT)} is reproduced byte for byte from the snapshot")
        return 0
    record = freeze(target, manifest)
    c = record["counts"]
    print(f"created {target.relative_to(REPO_ROOT)}: {c['matches']} files, {c['usable']} usable, "
          f"{record['states']} states, set checksum {record['set_checksum']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
