"""M3: build the chronological chase match-state datasets from the recorded Cricsheet snapshot.

Usage (from the repository root, after `python ml/download_data.py`):

    python ml/build_datasets.py             build, validate and write the report
    python ml/build_datasets.py --verify    rebuild in a temporary directory and check that every file is
                                            byte-identical to the existing build (reproducibility)

Every match is parsed with `ipl_core.parse`, and its states and features come from `ipl_core.states`
(the shared implementation). Nothing here recomputes a feature. Output (gitignored, data/processed/):

    data/processed/states-v<FEATURE_VERSION>/
        train.csv, validation.csv, test.csv, holdout.csv
                        non-terminal states only: the training and evaluation rows, chronological
        terminal.csv    the terminal state of every usable match (outcomes, for replay and audit)
        matches.csv     every match in the snapshot: split, status, exclusion reasons, counts, warnings
        manifest.json   source checksums, feature version, split boundaries, counts, file checksums
        validation.json results of ml/validate_datasets.py on the written files

and the tracked summary ml/reports/dataset-report.md. Outputs contain no timestamps, so the same snapshot
and code always produce byte-identical files.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

import ipl_core
from ipl_core import FEATURE_COLUMNS, FEATURE_VERSION
from ipl_core.chase import CHASE_WON, chase_progress
from ipl_core.match import Match
from ipl_core.parse import EXCLUSION_REASONS, parse_match
from ipl_core.splits import SPLIT_SEASONS, SPLITS, split_for_season
from ipl_core.states import MatchState, match_states

from snapshot import REPO_ROOT, load_manifest, read_matches

OUT_DIR = REPO_ROOT / "data" / "processed" / f"states-v{FEATURE_VERSION}"
REPORT_PATH = REPO_ROOT / "ml" / "reports" / "dataset-report.md"
MANIFEST_VERSION = 1

USABLE, EXCLUDED, UNDECIDED = "usable", "excluded", "undecided"

# Traceability and audit columns, then the nine model features (FEATURE_COLUMNS), then the outcome.
STATE_COLUMNS = (
    "match_id", "date", "split", "state_index", "delivery_seq", "actual_delivery",
    "target", "runs", "legal_balls_bowled", "wickets_fallen", "declared_unavailable", "effective_wickets_lost",
    *FEATURE_COLUMNS,
    "is_terminal", "outcome", "label",
)
MATCH_COLUMNS = (
    "match_id", "date", "season", "split", "status", "excluded_reason", "excluded_reasons",
    "batting_team", "bowling_team", "venue", "target", "winner", "chase_deliveries", "training_states",
    "terminal_state_index", "outcome", "label", "deliveries_after_decided", "warnings", "problems",
)
STATE_FILES = {split: f"{split}.csv" for split in SPLITS}
TERMINAL_FILE, MATCHES_FILE = "terminal.csv", "matches.csv"
MANIFEST_FILE, VALIDATION_FILE = "manifest.json", "validation.json"


# --------------------------------------------------------------------------------------------------
# Building
# --------------------------------------------------------------------------------------------------

def chronological_key(m: Match) -> tuple:
    """Matches by date; same-day matches by Cricsheet id (numeric ids compare numerically)."""
    return (m.date, len(m.match_id), m.match_id)


def state_row(m: Match, split: str, s: MatchState) -> dict:
    delivery = m.innings[1].deliveries[s.delivery_seq - 1] if s.delivery_seq else None
    row = {
        "match_id": s.match_id, "date": m.date.isoformat(), "split": split,
        "state_index": s.state_index, "delivery_seq": s.delivery_seq,
        "actual_delivery": delivery.actual_delivery if delivery else None,
        "target": s.target, "runs": s.runs, "legal_balls_bowled": s.legal_balls_bowled,
        "wickets_fallen": s.wickets_fallen, "declared_unavailable": s.declared_unavailable,
        "effective_wickets_lost": s.effective_wickets_lost,
    }
    row.update({name: getattr(s, name) for name in FEATURE_COLUMNS})
    row.update({"is_terminal": s.is_terminal, "outcome": s.outcome, "label": s.label})
    return row


def build_tables(matches: list[tuple[str, dict]]) -> tuple[dict[str, list[dict]], list[dict], list[dict]]:
    """Parse every match and return (state rows per split, terminal rows, match rows), chronological."""
    parsed = sorted((parse_match(data, match_id) for match_id, data in matches), key=chronological_key)
    states_by_split: dict[str, list[dict]] = {split: [] for split in SPLITS}
    terminal_rows, match_rows = [], []
    for m in parsed:
        split = split_for_season(m.season)
        info = {
            "match_id": m.match_id, "date": m.date.isoformat(), "season": m.season, "split": split,
            "excluded_reason": m.excluded_reason, "excluded_reasons": "|".join(m.excluded_reasons),
            "batting_team": m.chasing_team, "bowling_team": m.defending_team, "venue": m.venue,
            "target": m.target, "winner": m.winner,
            "chase_deliveries": len(m.innings[1].deliveries) if len(m.innings) >= 2 else None,
            "training_states": 0, "terminal_state_index": None, "outcome": None, "label": None,
            "deliveries_after_decided": None, "warnings": "|".join(m.warnings), "problems": "|".join(m.problems),
        }
        if m.excluded_reason is not None:
            match_rows.append({**info, "status": EXCLUDED})
            continue
        progress = chase_progress(m)
        states = match_states(m)
        info["deliveries_after_decided"] = progress.deliveries_after_decided
        info["warnings"] = "|".join((*m.warnings, *progress.warnings))
        if states[-1].label is None:     # chase ends undecided: no label is assigned, no rows written
            match_rows.append({**info, "status": UNDECIDED})
            continue
        last = states[-1]
        states_by_split[split].extend(state_row(m, split, s) for s in states[:-1])
        terminal_rows.append(state_row(m, split, last))
        match_rows.append({**info, "status": USABLE, "training_states": len(states) - 1,
                           "terminal_state_index": last.state_index, "outcome": last.outcome,
                           "label": last.label})
    return states_by_split, terminal_rows, match_rows


def cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, float):
        return repr(value)        # shortest round-trip representation: exact and reproducible
    return str(value)


def write_csv(path: Path, columns: tuple[str, ...], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows([cell(row[c]) for c in columns] for row in rows)


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def split_counts(split: str, states: list[dict], match_rows: list[dict]) -> dict:
    rows = [r for r in match_rows if r["split"] == split]
    usable = [r for r in rows if r["status"] == USABLE]
    excluded = [r for r in rows if r["status"] == EXCLUDED]
    by_reason = Counter(r["excluded_reason"] for r in excluded)
    any_reason = Counter(reason for r in excluded for reason in r["excluded_reasons"].split("|"))
    labels = Counter(r["label"] for r in states)
    return {
        "seasons": list(SPLIT_SEASONS[split]),
        "matches": len(rows),
        "usable_matches": len(usable),
        "excluded_matches": len(excluded),
        "excluded_by_primary_reason": {k: by_reason[k] for k in EXCLUSION_REASONS if by_reason[k]},
        "excluded_by_any_reason": {k: any_reason[k] for k in EXCLUSION_REASONS if any_reason[k]},
        "undecided_matches": sum(r["status"] == UNDECIDED for r in rows),
        "chase_won_matches": sum(r["outcome"] == CHASE_WON for r in usable),
        "chase_lost_matches": sum(r["outcome"] is not None and r["outcome"] != CHASE_WON for r in usable),
        "states": len(states),
        "label_1_states": labels[1],
        "label_0_states": labels[0],
        "terminal_states": len(usable),
        "first_date": min((r["date"] for r in usable), default=None),
        "last_date": max((r["date"] for r in usable), default=None),
    }


def build(matches: list[tuple[str, dict]], out_dir: Path, source: dict) -> dict:
    """Write the dataset files to out_dir and return the manifest (also written as manifest.json)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    states_by_split, terminal_rows, match_rows = build_tables(matches)
    files = {}
    for split, name in STATE_FILES.items():
        write_csv(out_dir / name, STATE_COLUMNS, states_by_split[split])
        files[name] = len(states_by_split[split])
    write_csv(out_dir / TERMINAL_FILE, STATE_COLUMNS, terminal_rows)
    files[TERMINAL_FILE] = len(terminal_rows)
    write_csv(out_dir / MATCHES_FILE, MATCH_COLUMNS, match_rows)
    files[MATCHES_FILE] = len(match_rows)

    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "dataset": "ipl chase match states",
        "feature_version": FEATURE_VERSION,
        "feature_columns": list(FEATURE_COLUMNS),
        "state_columns": list(STATE_COLUMNS),
        "ipl_core_version": ipl_core.__version__,
        "source": source,
        "splits": {split: split_counts(split, states_by_split[split], match_rows) for split in SPLITS},
        "files": {name: {"rows": rows, "sha256": sha256_file(out_dir / name)} for name, rows in files.items()},
    }
    (out_dir / MANIFEST_FILE).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def source_info(manifest: dict) -> dict:
    return {
        "dataset": manifest["dataset"],
        "archive": manifest["archive"]["path"],
        "archive_checksum": manifest["archive"]["checksum"],
        "contents_checksum": manifest["contents"]["checksum"],
        "json_files": manifest["contents"]["json_files"],
    }


# --------------------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------------------

def run(out_dir: Path, report_path: Path | None) -> int:
    import validate_datasets
    from dataset_report import write_report

    snapshot = load_manifest()
    matches = read_matches(snapshot)
    manifest = build(matches, out_dir, source_info(snapshot))
    checks = validate_datasets.validate(out_dir, matches)
    validate_datasets.write_results(out_dir / VALIDATION_FILE, checks)
    if report_path is not None:
        write_report(report_path, out_dir, manifest, checks)
    for check in checks:
        print(check.summary())
    failed = [c for c in checks if not c.passed]
    print(f"\n{out_dir}: {sum(f['rows'] for n, f in manifest['files'].items() if n in STATE_FILES.values())} "
          f"training/evaluation states; validation {'FAILED' if failed else 'passed'} "
          f"({len(checks) - len(failed)}/{len(checks)} checks)")
    return 1 if failed else 0


def verify(out_dir: Path) -> int:
    """Rebuild into a temporary directory and compare every file byte for byte with out_dir."""
    if not (out_dir / MANIFEST_FILE).is_file():
        print(f"{out_dir} has no build to verify; run `python ml/build_datasets.py` first")
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        status = run(Path(tmp), report_path=None)
        names = sorted(p.name for p in Path(tmp).iterdir())
        differ = [n for n in names if not (out_dir / n).is_file()
                  or (out_dir / n).read_bytes() != (Path(tmp) / n).read_bytes()]
    print("reproducible: all files byte-identical" if not differ else f"NOT reproducible, differing files: {differ}")
    return status or (1 if differ else 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=OUT_DIR, help=f"output directory (default: {OUT_DIR})")
    parser.add_argument("--verify", action="store_true", help="rebuild and check byte-identical output")
    args = parser.parse_args(argv)
    if args.verify:
        return verify(args.out)
    # the tracked report describes the default build only
    return run(args.out, REPORT_PATH if args.out.resolve() == OUT_DIR.resolve() else None)


if __name__ == "__main__":
    sys.exit(main())
