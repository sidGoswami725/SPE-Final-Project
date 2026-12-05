"""M3: validate a built match-state dataset against the raw Cricsheet snapshot.

Usage (from the repository root):

    python ml/validate_datasets.py [--dir data/processed/states-v2]

The checks read the CSV files as written (what M4 will train on) and recompute every number from the
raw Cricsheet JSON with a small, deliberately independent reading of the contract (revision 6). They do
not use the ipl_core parser or chase rules, so an error there shows up as a failed check. Only the
team/venue name tables (ipl_core.names, tested separately) are shared.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ipl_core.names import standard_team, standard_venue

from snapshot import load_manifest, read_matches

# Contract revision 6, section 1, restated independently of ipl_core.
FEATURES = ("runs_remaining", "balls_remaining", "wickets_remaining", "current_run_rate", "required_run_rate",
            "batting_team", "bowling_team", "venue", "season")
FEATURE_VERSION = 2
SPLIT_RULES = {"train": lambda y: 2008 <= y <= 2022, "validation": lambda y: y == 2023,
               "test": lambda y: 2024 <= y <= 2025, "holdout": lambda y: y == 2026}
SPLIT_ORDER = ("train", "validation", "test", "holdout")
STATE_FILES = {s: f"{s}.csv" for s in SPLIT_ORDER}
NOT_A_WICKET = {"retired hurt", "retired not out"}
BALLS, WICKETS = 120, 10
INT_COLUMNS = ("state_index", "target", "runs", "legal_balls_bowled", "wickets_fallen", "declared_unavailable",
               "effective_wickets_lost", "runs_remaining", "balls_remaining", "wickets_remaining", "season",
               "is_terminal")
MAX_EXAMPLES = 5


@dataclass
class Check:
    name: str
    description: str
    failures: list[str] = field(default_factory=list)
    count: int = 0                       # number of failing items (examples are capped)
    notes: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.count == 0

    def fail(self, message: str) -> None:
        self.count += 1
        if len(self.failures) < MAX_EXAMPLES:
            self.failures.append(message)

    def summary(self) -> str:
        status = "PASS" if self.passed else f"FAIL ({self.count})"
        return f"[{status}] {self.name}: {self.description}" + "".join(f"\n    - {f}" for f in self.failures)


# --------------------------------------------------------------------------------------------------
# Independent recomputation from the raw JSON
# --------------------------------------------------------------------------------------------------

def raw_chase(data: dict) -> dict:
    """Running chase totals from the raw JSON: index j = after the j-th recorded chase delivery."""
    regular = [inn for inn in data["innings"] if not inn.get("super_over")]
    first, chase = regular[0], regular[1]
    first_total = sum(d["runs"]["total"] for o in first["overs"] for d in o["deliveries"])
    target = chase.get("target", {}).get("runs", first_total + 1)
    runs = legal = fallen = 0
    points, labels = [(0, 0, 0)], [None]
    for over in chase["overs"]:
        for d in over["deliveries"]:
            runs += d["runs"]["total"]
            legal += not ({"wides", "noballs"} & d.get("extras", {}).keys())
            fallen += sum(w["kind"] not in NOT_A_WICKET for w in d.get("wickets", []))
            points.append((runs, legal, fallen))
            labels.append(d.get("actual_delivery"))
    info = data["info"]
    return {
        "target": target, "absent": len(chase.get("absent_hurt", [])), "points": points, "actual": labels,
        "batting_team": standard_team(chase["team"]), "bowling_team": standard_team(first["team"]),
        "venue": standard_venue(info["venue"]), "season": int(str(info["dates"][0])[:4]),
        "winner": standard_team(info["outcome"]["winner"]) if "winner" in info["outcome"] else None,
    }


def expected_state(raw: dict, j: int) -> dict:
    """Contract state j of the chase, computed literally from the contract's definitions."""
    runs, legal, fallen = raw["points"][j]
    declared = raw["absent"] if raw["absent"] and fallen >= WICKETS - raw["absent"] else 0
    runs_remaining, balls_remaining = raw["target"] - runs, BALLS - legal
    wickets_remaining = WICKETS - (fallen + declared)
    terminal = runs_remaining <= 0 or wickets_remaining <= 0 or legal >= BALLS
    outcome = None
    if terminal:
        outcome = "chase_won" if runs_remaining <= 0 else "chase_lost"
    return {
        "runs": runs, "legal_balls_bowled": legal, "wickets_fallen": fallen, "declared_unavailable": declared,
        "runs_remaining": runs_remaining, "balls_remaining": balls_remaining, "wickets_remaining": wickets_remaining,
        "current_run_rate": runs / (legal / 6) if legal else 0.0,
        "required_run_rate": None if terminal else runs_remaining / (balls_remaining / 6),
        "is_terminal": terminal, "outcome": outcome,
    }


# --------------------------------------------------------------------------------------------------
# Reading the dataset
# --------------------------------------------------------------------------------------------------

def read_rows(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return list(reader.fieldnames or []), list(reader)


def as_float(value: str) -> float | None:
    return None if value == "" else float(value)


def valid_rate(value: str) -> bool:
    try:
        return math.isfinite(float(value)) and float(value) >= 0
    except ValueError:
        return False


def close(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is b
    return math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)


# --------------------------------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------------------------------

def validate(out_dir: Path, matches: list[tuple[str, dict]]) -> list[Check]:
    raw_by_id = dict(matches)
    manifest = json.loads((out_dir / "manifest.json").read_text())
    c = {name: Check(name, desc) for name, desc in [
        ("files_and_schema", "all files present; state columns = audit columns + the 9 features in contract order"),
        ("missing_or_invalid_values", "no missing, non-numeric or non-finite values in training/evaluation rows"),
        ("target_and_runs_remaining", "target and runs_remaining = target - runs match the raw JSON"),
        ("legal_balls_and_balls_remaining", "legal balls and balls_remaining = 120 - legal balls match the raw JSON"),
        ("wickets_remaining", "wickets_remaining = 10 - effective wickets lost, recomputed from the raw JSON"),
        ("run_rates", "current_run_rate = runs/(legal/6) (0.0 before a legal ball); required_run_rate = "
                      "runs_remaining/(balls_remaining/6)"),
        ("categorical_features", "teams, venue and season match the raw JSON with the standard name tables"),
        ("initial_states", "every usable match starts with state 0: target, 120 balls, 10 wickets, run rate 0.0"),
        ("terminal_states", "training rows are exactly the states before the first terminal state; one terminal "
                            "row per usable match, with its outcome"),
        ("labels_and_outcomes", "label = 1 iff the recorded winner is the chasing team, constant per match, "
                                "agrees with the terminal outcome"),
        ("ordering_and_duplicates", "unique (match_id, state_index); contiguous state indexes; delivery_seq and "
                                    "actual_delivery trace each row to its source delivery; chronological order"),
        ("split_integrity", "each match in exactly one split, chosen by season; rows carry their split"),
        ("no_leakage_between_splits", "no match in two splits; every train date < validation < test < holdout"),
        ("excluded_and_undecided", "excluded and undecided matches produce no rows; every snapshot match listed once"),
        ("counts_and_manifest", "manifest counts and SHA-256 checksums match the files on disk"),
    ]}

    # files and schema
    expected_columns = manifest["state_columns"]
    feature_part = [col for col in expected_columns if col in FEATURES]
    if feature_part != list(FEATURES) or manifest["feature_columns"] != list(FEATURES):
        c["files_and_schema"].fail(f"feature columns {feature_part} differ from the contract's {list(FEATURES)}")
    if "target" in manifest["feature_columns"]:
        c["files_and_schema"].fail("target listed as a model feature")
    if manifest["feature_version"] != FEATURE_VERSION:
        c["files_and_schema"].fail(f"feature_version {manifest['feature_version']} != {FEATURE_VERSION}")
    tables = {}
    for name in [*STATE_FILES.values(), "terminal.csv", "matches.csv"]:
        path = out_dir / name
        if not path.is_file():
            c["files_and_schema"].fail(f"missing {name}")
            continue
        columns, rows = read_rows(path)
        if name != "matches.csv" and columns != expected_columns:
            c["files_and_schema"].fail(f"{name}: columns {columns} != manifest state_columns")
        tables[name] = rows
    if not c["files_and_schema"].passed:
        return list(c.values())

    match_rows = tables["matches.csv"]
    status = {r["match_id"]: r for r in match_rows}

    # every snapshot match listed once; excluded/undecided matches produce no rows
    listed = Counter(r["match_id"] for r in match_rows)
    for mid in sorted(set(raw_by_id) | set(listed)):
        if listed[mid] != 1:
            c["excluded_and_undecided"].fail(f"match {mid} listed {listed[mid]} times in matches.csv")
    for mid, data in raw_by_id.items():
        outcome = data["info"]["outcome"]
        must_exclude = outcome.get("result") in ("no result", "tie") or "method" in outcome
        if must_exclude and status.get(mid, {}).get("status") != "excluded":
            c["excluded_and_undecided"].fail(f"match {mid}: no result/tie/revised target but not excluded")

    # state rows, grouped per match (training rows of each split, plus terminal rows)
    per_match: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for split, name in STATE_FILES.items():
        for row in tables[name]:
            per_match[row["match_id"]].append((name, row))
            if row["is_terminal"] != "0" or row["outcome"]:
                c["terminal_states"].fail(f"{name}: terminal state {row['state_index']} of match {row['match_id']} "
                                          f"among the training/evaluation rows")
    terminal_by_match = defaultdict(list)
    for row in tables["terminal.csv"]:
        terminal_by_match[row["match_id"]].append(row)

    for mid in sorted(set(per_match) | set(terminal_by_match)):
        if status.get(mid, {}).get("status") != "usable":
            c["excluded_and_undecided"].fail(f"match {mid} has state rows but status "
                                             f"{status.get(mid, {}).get('status')}")
    for r in match_rows:
        if r["status"] == "usable" and r["match_id"] not in per_match:
            c["excluded_and_undecided"].fail(f"usable match {r['match_id']} has no training rows")

    # split integrity and leakage
    files_of_match = defaultdict(set)
    for mid, rows in per_match.items():
        files_of_match[mid] |= {name for name, _ in rows}
    for mid, names in files_of_match.items():
        if len(names) > 1:
            c["no_leakage_between_splits"].fail(f"match {mid} appears in {sorted(names)}")
    for r in match_rows:
        rule = SPLIT_RULES.get(r["split"])
        if rule is None or not rule(int(r["season"])) or int(r["season"]) != int(r["date"][:4]):
            c["split_integrity"].fail(f"match {r['match_id']} season {r['season']} assigned to {r['split']}")
        if r["match_id"] in raw_by_id and int(r["season"]) != int(str(raw_by_id[r["match_id"]]["info"]["dates"][0])[:4]):
            c["split_integrity"].fail(f"match {r['match_id']} season differs from its raw date")
    dates = {s: [r["date"] for r in match_rows if r["split"] == s and r["status"] == "usable"] for s in SPLIT_ORDER}
    present = [s for s in SPLIT_ORDER if dates[s]]
    for earlier, later in zip(present, present[1:]):
        if max(dates[earlier]) >= min(dates[later]):
            c["no_leakage_between_splits"].fail(f"{earlier} ends {max(dates[earlier])} but {later} starts "
                                                f"{min(dates[later])}")

    # chronological order inside each file
    for name in [*STATE_FILES.values(), "terminal.csv"]:
        keys = [(r["date"], len(r["match_id"]), r["match_id"], int(r["state_index"])) for r in tables[name]]
        if keys != sorted(keys):
            c["ordering_and_duplicates"].fail(f"{name} is not in chronological order")

    # per-match row checks against the raw JSON
    for mid, rows in sorted(per_match.items()):
        meta = status[mid]
        raw = raw_chase(raw_by_id[mid])
        split_name = STATE_FILES.get(meta["split"])
        for name, row in rows:
            if name != split_name or row["split"] != meta["split"]:
                c["split_integrity"].fail(f"match {mid} row in {name} with split {row['split']}, expected "
                                          f"{meta['split']}")
        training = [row for _, row in rows]
        terminal = terminal_by_match.get(mid, [])
        if len(terminal) != 1:
            c["terminal_states"].fail(f"match {mid}: {len(terminal)} terminal rows")
            continue
        check_match_rows(c, mid, raw, training, terminal, meta)

    # counts and checksums
    for name, info in manifest["files"].items():
        path = out_dir / name
        if "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest() != info["sha256"]:
            c["counts_and_manifest"].fail(f"{name}: checksum differs from the manifest")
        rows = len(tables[name]) if name in tables else None
        if rows != info["rows"]:
            c["counts_and_manifest"].fail(f"{name}: {rows} rows, manifest says {info['rows']}")
    for split in SPLIT_ORDER:
        counts = manifest["splits"][split]
        usable = [r for r in match_rows if r["split"] == split and r["status"] == "usable"]
        labels = Counter(r["label"] for r in tables[STATE_FILES[split]])
        observed = {"usable_matches": len(usable), "states": len(tables[STATE_FILES[split]]),
                    "label_1_states": labels["1"], "label_0_states": labels["0"],
                    "matches": sum(r["split"] == split for r in match_rows)}
        for key, value in observed.items():
            if counts[key] != value:
                c["counts_and_manifest"].fail(f"{split}.{key}: manifest {counts[key]}, files {value}")
        if sum(int(r["training_states"]) for r in usable) != observed["states"]:
            c["counts_and_manifest"].fail(f"{split}: matches.csv training_states do not sum to the row count")

    feature_vectors = Counter()
    for name in STATE_FILES.values():
        for r in tables[name]:
            feature_vectors[(r["match_id"], *(r[f] for f in FEATURES))] += 1
    repeated = sum(n - 1 for n in feature_vectors.values() if n > 1)
    c["ordering_and_duplicates"].notes.append(f"{repeated} rows repeat an earlier feature vector of the same match")
    return list(c.values())


def check_match_rows(c: dict[str, Check], mid: str, raw: dict, training: list[dict], terminal: list[dict],
                     meta: dict) -> None:
    rows = training + terminal
    indexes = [int(r["state_index"]) for r in rows]
    if indexes != list(range(len(rows))):
        c["ordering_and_duplicates"].fail(f"match {mid}: state indexes {indexes[:3]}... not contiguous from 0")
        return

    # first terminal state, recomputed independently
    first_terminal = next((j for j in range(len(raw["points"])) if expected_state(raw, j)["is_terminal"]), None)
    if first_terminal is None or len(training) != first_terminal:
        c["terminal_states"].fail(f"match {mid}: {len(training)} training rows, raw chase first decided at "
                                  f"{first_terminal}")
        return
    if int(meta["training_states"]) != len(training):
        c["counts_and_manifest"].fail(f"match {mid}: matches.csv training_states {meta['training_states']}")

    expected_label = int(raw["winner"] == raw["batting_team"])
    for r in rows:
        j = int(r["state_index"])
        e = expected_state(raw, j)
        where = f"match {mid} state {j}"
        is_terminal_row = j == len(training)

        invalid = [col for col in INT_COLUMNS + ("label",) if not r[col].lstrip("-").isdigit()]
        rates = ("current_run_rate",) if is_terminal_row else ("current_run_rate", "required_run_rate")
        invalid += [col for col in rates if not valid_rate(r[col])]
        invalid += [col for col in ("batting_team", "bowling_team", "venue", "date", "match_id", "split") if not r[col]]
        if invalid:
            c["missing_or_invalid_values"].fail(f"{where}: invalid {', '.join(f'{k}={r[k]!r}' for k in invalid)}")
            continue

        if int(r["target"]) != raw["target"] or int(r["runs"]) != e["runs"] \
                or int(r["runs_remaining"]) != e["runs_remaining"] \
                or int(r["runs_remaining"]) != int(r["target"]) - int(r["runs"]):
            c["target_and_runs_remaining"].fail(f"{where}: target/runs/runs_remaining {r['target']}/{r['runs']}/"
                                                f"{r['runs_remaining']}, raw {raw['target']}/{e['runs']}")
        if int(r["legal_balls_bowled"]) != e["legal_balls_bowled"] or int(r["balls_remaining"]) != e["balls_remaining"]:
            c["legal_balls_and_balls_remaining"].fail(f"{where}: legal/balls_remaining {r['legal_balls_bowled']}/"
                                                      f"{r['balls_remaining']}, raw {e['legal_balls_bowled']}")
        if (int(r["wickets_fallen"]), int(r["declared_unavailable"]), int(r["wickets_remaining"])) != \
                (e["wickets_fallen"], e["declared_unavailable"], e["wickets_remaining"]) \
                or int(r["effective_wickets_lost"]) != e["wickets_fallen"] + e["declared_unavailable"]:
            c["wickets_remaining"].fail(f"{where}: wickets {r['wickets_fallen']}+{r['declared_unavailable']} -> "
                                        f"{r['wickets_remaining']} remaining, raw {e['wickets_fallen']}+"
                                        f"{e['declared_unavailable']}")
        if not close(as_float(r["current_run_rate"]), e["current_run_rate"]) \
                or not close(as_float(r["required_run_rate"]), e["required_run_rate"]):
            c["run_rates"].fail(f"{where}: rates {r['current_run_rate']}/{r['required_run_rate']}, expected "
                                f"{e['current_run_rate']}/{e['required_run_rate']}")
        if (r["batting_team"], r["bowling_team"], r["venue"], int(r["season"])) != \
                (raw["batting_team"], raw["bowling_team"], raw["venue"], raw["season"]):
            c["categorical_features"].fail(f"{where}: {r['batting_team']}/{r['bowling_team']}/{r['venue']}/"
                                           f"{r['season']}")
        expected_seq = "" if j == 0 else str(j)
        expected_actual = (raw["actual"][j] or "") if j else ""
        if r["delivery_seq"] != expected_seq or r["actual_delivery"] != expected_actual:
            c["ordering_and_duplicates"].fail(f"{where}: delivery_seq {r['delivery_seq']!r} actual_delivery "
                                              f"{r['actual_delivery']!r}, raw {expected_actual!r}")
        if int(r["is_terminal"]) != int(is_terminal_row) or (r["outcome"] or None) != e["outcome"] \
                or e["is_terminal"] != is_terminal_row:
            c["terminal_states"].fail(f"{where}: is_terminal {r['is_terminal']} outcome {r['outcome']!r}, "
                                      f"expected {e['outcome']!r}")
        if r["label"] != str(expected_label):
            c["labels_and_outcomes"].fail(f"{where}: label {r['label']}, recorded winner gives {expected_label}")

    s0 = rows[0]
    if (int(s0["runs_remaining"]), int(s0["balls_remaining"]), int(s0["wickets_remaining"]),
            as_float(s0["current_run_rate"]), s0["delivery_seq"]) != (raw["target"], BALLS, WICKETS, 0.0, ""):
        c["initial_states"].fail(f"match {mid}: state 0 is {s0['runs_remaining']}/{s0['balls_remaining']}/"
                                 f"{s0['wickets_remaining']}")
    outcome = terminal[0]["outcome"]
    if (outcome == "chase_won") != bool(expected_label) or meta["outcome"] != outcome \
            or meta["label"] != str(expected_label):
        c["labels_and_outcomes"].fail(f"match {mid}: terminal outcome {outcome} vs recorded winner {raw['winner']}")


def write_results(path: Path, checks: list[Check]) -> None:
    results = {"passed": all(ch.passed for ch in checks),
               "checks": [{**asdict(ch), "passed": ch.passed} for ch in checks]}
    path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    from build_datasets import OUT_DIR, VALIDATION_FILE

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", type=Path, default=OUT_DIR, help=f"dataset directory (default: {OUT_DIR})")
    args = parser.parse_args(argv)
    checks = validate(args.dir, read_matches(load_manifest()))
    write_results(args.dir / VALIDATION_FILE, checks)
    for ch in checks:
        print(ch.summary())
    return 0 if all(ch.passed for ch in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
