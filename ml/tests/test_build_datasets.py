"""M3 dataset pipeline: build, validation (including deliberately corrupted datasets), reproducibility."""

import copy
import csv
import json
from pathlib import Path

import pytest

import build_datasets
import validate_datasets
from build_datasets import build
from ipl_core.parse import parse_match
from ipl_core.states import match_states

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "data" / "fixtures" / "cricsheet"
SOURCE = {"dataset": "fixtures", "archive": "data/fixtures/cricsheet", "archive_checksum": "-",
          "contents_checksum": "-", "json_files": 0}


def fixture_matches():
    """The 17 real fixtures plus three modified copies covering cases the fixtures lack."""
    matches = [(p.stem, json.loads(p.read_text())) for p in sorted(FIXTURES.glob("*.json"))]
    by_id = dict(matches)
    holdout = copy.deepcopy(by_id["734039"])                  # a 2026 match (no real 2026 fixture)
    holdout["info"]["dates"], holdout["info"]["season"] = ["2026-04-10"], "2026"
    undecided = copy.deepcopy(by_id["1359480"])               # drop the first (legal, dot) chase ball:
    undecided["innings"][1]["overs"][0]["deliveries"].pop(0)  # 119 legal balls, 7 down -> undecided
    undecided["info"]["dates"] = ["2023-04-04"]
    disagree = copy.deepcopy(by_id["1304080"])                # chase lost on the field, recorded as won
    disagree["info"]["outcome"] = {"winner": disagree["innings"][1]["team"], "by": {"wickets": 2}}
    disagree["info"]["dates"] = ["2022-04-23"]
    return matches + [("9000001", holdout), ("9000002", undecided), ("9000003", disagree)]


@pytest.fixture(scope="module")
def matches():
    return fixture_matches()


@pytest.fixture(scope="module")
def built(matches, tmp_path_factory):
    out = tmp_path_factory.mktemp("states")
    return out, build(matches, out, SOURCE)


def read(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def write(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def test_fixture_build_counts_per_split(built):
    _, manifest = built
    counts = {s: (c["matches"], c["usable_matches"], c["excluded_matches"], c["undecided_matches"])
              for s, c in manifest["splits"].items()}
    assert counts == {"train": (12, 9, 3, 0), "validation": (3, 1, 1, 1), "test": (4, 1, 3, 0),
                      "holdout": (1, 1, 0, 0)}
    assert manifest["splits"]["train"]["excluded_by_primary_reason"] == {
        "tie": 1, "dls_or_revised_target": 1, "outcome_disagreement": 1}
    assert manifest["feature_version"] == 2 and "target" not in manifest["feature_columns"]


def test_fixture_build_passes_every_validation_check(built, matches):
    out, _ = built
    checks = validate_datasets.validate(out, matches)
    assert [c.name for c in checks if not c.passed] == []
    assert len(checks) == 15


def test_rows_are_the_shared_ipl_core_states(built, matches):
    """Rows come from ipl_core.states unchanged: non-terminal states in the split file, terminal separately."""
    out, _ = built
    train, terminal = read(out / "train.csv"), read(out / "terminal.csv")
    for match_id in ("1082591", "1175358", "335994"):
        states = match_states(parse_match(dict(matches)[match_id], match_id))
        rows = [r for r in train if r["match_id"] == match_id]
        assert len(rows) == len(states) - 1 and all(r["is_terminal"] == "0" for r in rows)
        assert [float(r["required_run_rate"]) for r in rows] == [s.required_run_rate for s in states[:-1]]
        assert [int(r["wickets_remaining"]) for r in rows] == [s.wickets_remaining for s in states[:-1]]
        [last] = [r for r in terminal if r["match_id"] == match_id]
        assert (int(last["state_index"]), last["outcome"], last["required_run_rate"]) == (
            states[-1].state_index, states[-1].outcome, "")


def test_excluded_undecided_and_disagreeing_matches_produce_no_rows(built):
    out, _ = built
    status = {r["match_id"]: r for r in read(out / "matches.csv")}
    assert status["9000002"]["status"] == "undecided" and status["9000002"]["label"] == ""
    assert "chase ends without a terminal point" in status["9000002"]["warnings"]
    assert status["9000003"]["excluded_reason"] == "outcome_disagreement" and status["9000003"]["problems"]
    assert status["980943"]["excluded_reasons"] == "dls_or_revised_target|reduced_overs"
    with_rows = {r["match_id"] for name in ("train", "validation", "test", "holdout", "terminal")
                 for r in read(out / f"{name}.csv")}
    assert with_rows == {mid for mid, r in status.items() if r["status"] == "usable"}


def test_split_files_are_chronological_and_keep_whole_matches(built):
    out, _ = built
    seen = {}
    for split in ("train", "validation", "test", "holdout"):
        rows = read(out / f"{split}.csv")
        assert {r["split"] for r in rows} == {split}
        assert rows == sorted(rows, key=lambda r: (r["date"], len(r["match_id"]), r["match_id"],
                                                   int(r["state_index"])))
        for r in rows:
            assert seen.setdefault(r["match_id"], split) == split
    assert seen["9000001"] == "holdout" and seen["1359480"] == "validation"


def test_build_is_byte_identical_when_repeated(matches, built, tmp_path):
    out, manifest = built
    again = build(list(reversed(matches)), tmp_path, SOURCE)     # input order does not matter
    assert again == manifest
    for name in [*manifest["files"], "manifest.json"]:
        assert (tmp_path / name).read_bytes() == (out / name).read_bytes()


# --- the validator detects corrupted datasets -------------------------------------------------------

def corrupt_first(rows, match_id, state_index, **changes):
    for r in rows:
        if r["match_id"] == match_id and r["state_index"] == str(state_index):
            r.update(changes)
            return rows
    raise AssertionError("row not found")


CORRUPTIONS = {
    "runs_remaining": ("train.csv", lambda rows: corrupt_first(rows, "1082591", 10, runs_remaining="1"),
                       "target_and_runs_remaining"),
    "target": ("train.csv", lambda rows: corrupt_first(rows, "1082591", 0, target="207", runs_remaining="207"),
               "target_and_runs_remaining"),
    "balls_remaining": ("train.csv", lambda rows: corrupt_first(rows, "1304080", 52, balls_remaining="69"),
                        "legal_balls_and_balls_remaining"),
    "wickets_remaining": ("train.csv", lambda rows: corrupt_first(rows, "1175358", 30, wickets_remaining="2"),
                          "wickets_remaining"),
    "required_run_rate": ("train.csv", lambda rows: corrupt_first(rows, "335988", 5, required_run_rate="1.5"),
                          "run_rates"),
    "missing_value": ("validation.csv", lambda rows: corrupt_first(rows, "1359480", 3, current_run_rate=""),
                      "missing_or_invalid_values"),
    "infinite_value": ("validation.csv", lambda rows: corrupt_first(rows, "1359480", 3, required_run_rate="inf"),
                       "missing_or_invalid_values"),
    "venue": ("test.csv", lambda rows: corrupt_first(rows, "1473453", 0, venue="Somewhere"),
              "categorical_features"),
    "label": ("train.csv", lambda rows: corrupt_first(rows, "335994", 7, label="0"), "labels_and_outcomes"),
    "delivery_seq": ("train.csv", lambda rows: corrupt_first(rows, "335994", 7, delivery_seq="8"),
                     "ordering_and_duplicates"),
    "missing_state": ("train.csv", lambda rows: [r for r in rows if not (r["match_id"] == "729309"
                                                                        and r["state_index"] == "40")],
                      "ordering_and_duplicates"),
    "duplicate_state": ("train.csv", lambda rows: rows[:5] + [dict(rows[4])] + rows[5:], "ordering_and_duplicates"),
    "unordered": ("train.csv", lambda rows: list(reversed(rows)), "ordering_and_duplicates"),
    "missing_terminal": ("terminal.csv", lambda rows: rows[1:], "terminal_states"),
    "dropped_column": ("holdout.csv", lambda rows: [{k: v for k, v in r.items() if k != "venue"} for r in rows],
                       "files_and_schema"),
    "match_listed_twice": ("matches.csv", lambda rows: rows + rows[:1], "excluded_and_undecided"),
    "split_not_by_season": ("matches.csv", lambda rows: [{**r, "split": "test"} if r["match_id"] == "335988" else r
                                                         for r in rows], "split_integrity"),
    "season_not_raw_date": ("matches.csv", lambda rows: [{**r, "season": "2021", "date": "2021-04-22"}
                                                         if r["match_id"] == "1304080" else r for r in rows],
                            "split_integrity"),
    "date_overlap": ("matches.csv", lambda rows: [{**r, "date": "2023-12-31"} if r["match_id"] == "1304080" else r
                                                  for r in rows], "no_leakage_between_splits"),
    "training_states_count": ("matches.csv", lambda rows: [{**r, "training_states": "5"}
                                                           if r["match_id"] == "335988" else r for r in rows],
                              "counts_and_manifest"),
    "match_outcome": ("matches.csv", lambda rows: [{**r, "outcome": "chase_lost"} if r["match_id"] == "335988" else r
                                                   for r in rows], "labels_and_outcomes"),
    "terminal_flag": ("terminal.csv", lambda rows: [{**r, "is_terminal": "0", "outcome": ""}
                                                    if r["match_id"] == "335988" else r for r in rows],
                      "terminal_states"),
    "wrong_split_column": ("test.csv", lambda rows: [{**r, "split": "train"} for r in rows], "split_integrity"),
}


@pytest.mark.parametrize("name", sorted(CORRUPTIONS))
def test_validator_detects_corruption(built, matches, tmp_path, name):
    out, _ = built
    for f in out.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    file, change, expected_check = CORRUPTIONS[name]
    write(tmp_path / file, change(read(tmp_path / file)))
    failed = {c.name for c in validate_datasets.validate(tmp_path, matches) if not c.passed}
    assert expected_check in failed
    if expected_check == "files_and_schema":
        assert failed == {"files_and_schema"}     # validation stops: other checks need the right columns
    else:
        assert "counts_and_manifest" in failed    # any edit also breaks the manifest checksum


def test_validator_detects_a_terminal_state_among_training_rows(built, matches, tmp_path):
    out, _ = built
    for f in out.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    terminal = read(tmp_path / "terminal.csv")
    moved = next(r for r in terminal if r["match_id"] == "335994")
    write(tmp_path / "terminal.csv", [r for r in terminal if r is not moved])
    train = read(tmp_path / "train.csv")
    end = max(i for i, r in enumerate(train) if r["match_id"] == "335994")
    write(tmp_path / "train.csv", train[:end + 1] + [moved] + train[end + 1:])
    [check] = [c for c in validate_datasets.validate(tmp_path, matches) if c.name == "terminal_states"]
    assert not check.passed
    assert any("among the training/evaluation rows" in f for f in check.failures)


def test_validator_detects_states_that_stop_before_the_real_terminal_state(built, matches, tmp_path):
    out, _ = built
    for f in out.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    train = read(tmp_path / "train.csv")
    last = max(i for i, r in enumerate(train) if r["match_id"] == "729309")
    write(tmp_path / "train.csv", train[:last] + train[last + 1:])
    terminal = read(tmp_path / "terminal.csv")
    write(tmp_path / "terminal.csv", [{**r, "state_index": train[last]["state_index"]} if r["match_id"] == "729309"
                                      else r for r in terminal])
    [check] = [c for c in validate_datasets.validate(tmp_path, matches) if c.name == "terminal_states"]
    assert any("raw chase first decided at" in f for f in check.failures)


def test_report_summarises_the_build(built, matches, tmp_path):
    from dataset_report import write_report

    out, manifest = built
    checks = validate_datasets.validate(out, matches)
    write_report(tmp_path / "report.md", out, manifest, checks)
    text = (tmp_path / "report.md").read_text()
    assert "**15/15 checks passed**" in text
    assert "| train | 2008–2022 | 12 | 9 | 3 | 0 |" in text
    assert "| validation | 2023–2023 | 3 | 1 | 1 | 1 |" in text
    assert "absent-hurt batter | usable | 1 | 1175358" in text
    assert "chase ends without a terminal state | undecided | 1 | 9000002" in text
    assert "all out with absent hurt 1" in text
    checks[0].fail("demo failure")
    write_report(tmp_path / "failed.md", out, manifest, checks)
    assert "**FAIL (1)**" in (tmp_path / "failed.md").read_text()
    assert "- `files_and_schema`: demo failure" in (tmp_path / "failed.md").read_text()


def test_validator_detects_a_match_leaking_into_two_splits(built, matches, tmp_path):
    out, _ = built
    for f in out.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    train = read(tmp_path / "train.csv")
    leaked = [r for r in train if r["match_id"] == "1304080"][:3]
    write(tmp_path / "test.csv", read(tmp_path / "test.csv") + leaked)
    failed = {c.name for c in validate_datasets.validate(tmp_path, matches) if not c.passed}
    assert {"no_leakage_between_splits", "split_integrity"} <= failed


def test_validator_detects_rows_of_excluded_matches(built, matches, tmp_path):
    out, _ = built
    for f in out.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    rows = read(tmp_path / "test.csv")
    write(tmp_path / "test.csv", rows + [{**rows[0], "match_id": "1426298", "date": "2025-12-31"}])
    failed = {c.name for c in validate_datasets.validate(tmp_path, matches) if not c.passed}
    assert "excluded_and_undecided" in failed


def test_validator_detects_unexcluded_tie_and_missing_files(built, matches, tmp_path):
    out, _ = built
    for f in out.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    status = read(tmp_path / "matches.csv")
    write(tmp_path / "matches.csv", [{**r, "status": "usable"} if r["match_id"] == "1216517" else r for r in status])
    failed = {c.name for c in validate_datasets.validate(tmp_path, matches) if not c.passed}
    assert "excluded_and_undecided" in failed
    (tmp_path / "holdout.csv").unlink()
    [schema] = [c for c in validate_datasets.validate(tmp_path, matches) if c.name == "files_and_schema"]
    assert not schema.passed and "missing holdout.csv" in schema.failures


def test_validator_detects_feature_list_drift(built, matches, tmp_path):
    out, _ = built
    for f in out.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    manifest["feature_columns"] = manifest["feature_columns"] + ["target"]
    manifest["feature_version"] = 1
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    [schema] = [c for c in validate_datasets.validate(tmp_path, matches) if c.name == "files_and_schema"]
    assert schema.count == 3


def test_check_summary_and_results_file(tmp_path):
    check = validate_datasets.Check("x", "demo")
    for i in range(7):
        check.fail(f"problem {i}")
    assert check.count == 7 and len(check.failures) == validate_datasets.MAX_EXAMPLES
    assert check.summary().startswith("[FAIL (7)] x: demo")
    validate_datasets.write_results(tmp_path / "v.json", [check])
    assert json.loads((tmp_path / "v.json").read_text())["passed"] is False


# --- the full snapshot (skipped where data/raw/ does not hold the recorded archive) ------------------

def snapshot_available():
    from snapshot import load_manifest
    return (REPO_ROOT / load_manifest()["archive"]["path"]).is_file()


@pytest.mark.snapshot
@pytest.mark.skipif(not snapshot_available(), reason="recorded Cricsheet snapshot not in data/raw/")
def test_full_snapshot_build_validates_and_is_reproducible(tmp_path, capsys):
    first, second = tmp_path / "a", tmp_path / "b"
    assert build_datasets.main(["--out", str(first)]) == 0
    assert build_datasets.main(["--verify", "--out", str(first)]) == 0
    assert "reproducible: all files byte-identical" in capsys.readouterr().out
    manifest = json.loads((first / "manifest.json").read_text())
    usable = {s: c["usable_matches"] for s, c in manifest["splits"].items()}
    assert usable == {"train": 906, "validation": 71, "test": 138, "holdout": 70}
    assert sum(c["excluded_matches"] for c in manifest["splits"].values()) == 58
    assert sum(c["undecided_matches"] for c in manifest["splits"].values()) == 0
    assert {s: c["states"] for s, c in manifest["splits"].items()} == {
        "train": 105437, "validation": 8428, "test": 15941, "holdout": 8081}
    assert json.loads((first / "validation.json").read_text())["passed"] is True
    assert validate_datasets.main(["--dir", str(first)]) == 0
    assert build_datasets.main(["--verify", "--out", str(second)]) == 1      # nothing to verify yet


def test_snapshot_reader_refuses_a_missing_or_altered_archive(tmp_path):
    import snapshot

    manifest = {"archive": {"path": "data/raw/x.zip", "checksum": "sha256:" + "0" * 64}}
    with pytest.raises(SystemExit, match="not found"):
        snapshot.read_matches(manifest, repo_root=tmp_path)
    (tmp_path / "data" / "raw").mkdir(parents=True)
    (tmp_path / "data" / "raw" / "x.zip").write_bytes(b"not the recorded archive")
    with pytest.raises(SystemExit, match="does not match the manifest checksum"):
        snapshot.read_matches(manifest, repo_root=tmp_path)
