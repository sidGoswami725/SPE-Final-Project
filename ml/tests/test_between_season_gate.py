"""Between-season retraining (docs/contracts.md amendment A11): the frozen 2024-2025 set validation-v2, the gate
comparing a candidate trained up to 2023 with the champion on it, and promotion through it.

Uses the committed frozen sets and the committed champion, read only. Candidates are controlled variants of the
champion's pipeline whose metadata records a 2008-2023 training window; promotion runs on a temporary copy of
models/. The real 2008-2023 candidate is trained and gated in the rehearsal, not here.
"""

import json
import shutil

import pandas as pd
import pytest

import freeze_eval_set as F
import modeling as M
import promote as P
import quality_gate as G
from ipl_core import FEATURE_COLUMNS
from ipl_core.model import load_bundle, load_champion
from test_promote import NOW, snapshot
from test_quality_gate import CHAMPION, MODELS, PROCESSED, flip, scale, shift, write_variant

V1, V2 = "validation-v1", "validation-v2"
V2_CHECKSUM = "sha256:b3438a548c5db9bbb53749403e232935e7c74cf9eec23413c60fe8765f035a0b"


@pytest.fixture(scope="module")
def v2():
    return G.load_eval_set(name=V2)


@pytest.fixture(scope="module")
def champion():
    return load_champion(MODELS)


def trained_to_2023(champion) -> dict:
    """Metadata of a candidate trained on 2008-2023, as ml/train_candidate.py records it."""
    return {"training": {**champion.metadata["training"], "seasons": [2008, 2023]},
            "split": {"train_until": 2023, "gate_eval_set": {"name": V2, "seasons": [2024, 2025]}}}


def candidate(root, champion, version, change):
    return write_variant(root, champion, version, change, **trained_to_2023(champion))


# --- the registry and the frozen set ---------------------------------------------------------------------

def test_the_registry_keeps_validation_v1_as_the_default():
    assert sorted(G.EVAL_SETS) == [V1, V2] and G.DEFAULT_EVAL_SET == V1
    v1 = G.EVAL_SETS[V1]
    assert (v1.seasons, v1.checksum) == ((2023,), "sha256:e687214e8fedbea4dc5c9e3b483003c7720499a37f8083e268747d2ae0c5f042")
    assert (G.EVAL_SET_NAME, G.EVAL_SEASONS, G.EVAL_SET_CHECKSUM, G.PURPOSE) == (V1, v1.seasons, v1.checksum, v1.purpose)
    assert (G.EVAL_SETS[V2].seasons, G.EVAL_SETS[V2].checksum) == ((2024, 2025), V2_CHECKSUM)
    assert G.MARGINS == {"log_loss": 0.005, "brier": 0.002} and G.BOOTSTRAP_RESAMPLES == 2000   # rule unchanged


def test_validation_v2_is_the_2024_and_2025_seasons(v2):
    d = v2.describe()
    assert (d["name"], d["checksum"], d["seasons"]) == (V2, V2_CHECKSUM, [2024, 2025])
    assert v2.manifest["counts"] == {"matches": 145, "usable": 138, "undecided": 0,
                                     "excluded_by_primary_reason": {"dls_or_revised_target": 1, "no_result": 3,
                                                                    "reduced_overs": 2, "tie": 1}}
    assert (len(v2.rows), v2.rows["match_id"].nunique()) == (15941, 138)
    assert "one-time M4 test set" in d["purpose"] and "not independent evaluation evidence" in d["purpose"]
    readme = (v2.path / "README.md").read_text()
    assert "2024, 2025 IPL seasons" in readme and d["purpose"] in readme


def test_the_two_sets_share_no_match():
    files = {name: set(json.loads((spec.path / "manifest.json").read_text())["files"])
             for name, spec in G.EVAL_SETS.items()}
    assert not files[V1] & files[V2]


@pytest.mark.skipif(not (PROCESSED / "test.csv").is_file(), reason="M3 build (data/processed) not present")
def test_v2_states_equal_the_m3_test_rows(v2):
    test = M.load_split(PROCESSED, "test")
    cols = ["match_id", *FEATURE_COLUMNS, "label"]
    pd.testing.assert_frame_equal(v2.rows[cols].reset_index(drop=True), test[cols].reset_index(drop=True),
                                  check_dtype=False)


def test_the_gate_reproduces_the_champions_recorded_2024_2025_test_metrics(v2, champion):
    report = G.first_model(champion, v2)
    recorded = champion.metadata["historical_m4_results"]["test_2024_2025"]
    assert report["metrics"]["candidate"]["match_weighted"] == recorded["match_weighted"]   # exactly
    assert (report["metrics"]["candidate"]["n_matches"], report["metrics"]["candidate"]["n_states"]) == (138, 15941)


@pytest.mark.snapshot
@pytest.mark.skipif(not (G.REPO_ROOT / "data" / "raw" / "ipl_json-20261202.zip").is_file(),
                    reason="recorded Cricsheet snapshot not in data/raw/")
def test_freeze_reproduces_validation_v2_byte_for_byte():
    from snapshot import load_manifest
    assert F.verify(G.EVAL_SETS[V2].path, load_manifest()) == []


def test_freeze_refuses_existing_and_unregistered_sets(tmp_path):
    (tmp_path / V2).mkdir()
    with pytest.raises(SystemExit, match="never modified"):
        F.freeze(tmp_path / V2, {})
    with pytest.raises(SystemExit, match="not a registered evaluation set"):
        F.build({}, tmp_path, name="validation-v3")


def test_unknown_or_mislabelled_sets_are_refused(tmp_path):
    with pytest.raises(G.GateError, match="unknown evaluation set"):
        G.load_eval_set(name="validation-v3")
    for path, name, other in ((G.EVAL_SETS[V1].path, V2, V1), (G.EVAL_SETS[V2].path, V1, V2)):
        with pytest.raises(G.GateError, match="the gate requires"):           # the pinned checksum catches it ...
            G.load_eval_set(path, name=name)
        with pytest.raises(G.GateError, match=f"named '{other}' in its manifest"):   # ... and so does the name
            G.load_eval_set(path, expected_checksum=None, name=name)


def test_a_tampered_v2_file_is_refused(tmp_path):
    copy = tmp_path / V2
    shutil.copytree(G.EVAL_SETS[V2].path, copy)
    f = sorted(copy.glob("1*.json"))[0]
    f.write_bytes(f.read_bytes().replace(b'"runs"', b'"runs" ', 1))
    with pytest.raises(G.GateError, match="does not match its manifest checksum"):
        G.load_eval_set(copy, name=V2)


# --- leakage guard per set ---------------------------------------------------------------------------

def test_a_2023_candidate_is_gated_on_v2_and_refused_on_v1(tmp_path, champion, v2):
    cand = load_bundle(candidate(tmp_path, champion, "cand-2023", scale(1.02)))
    v1 = G.load_eval_set()
    with pytest.raises(G.GateError, match="in-sample"):
        G.compare(cand, champion, v1)
    with pytest.raises(G.GateError, match="in-sample"):
        G.first_model(cand, v1)
    assert G.compare(cand, champion, v2)["result"] == G.PASSED


@pytest.mark.parametrize("change", [
    {"training": {"seasons": [2008, 2024]}},
    {"split": {"train_until": 2024}},
    {"training": {"seasons": [2008, 2026]}},
    {"training": {}},
])
def test_bundles_trained_on_v2_seasons_are_refused(tmp_path, champion, v2, change):
    bad = load_bundle(write_variant(tmp_path, champion, "leaky", scale(1.02), **change))
    with pytest.raises(G.GateError, match="in-sample|training seasons"):
        G.compare(bad, champion, v2)


# --- compare mode on v2 -------------------------------------------------------------------------------

@pytest.mark.parametrize(("change", "result", "outcome", "code"), [
    (scale(1.02), G.PASSED, G.NON_INFERIOR, 0),
    (shift(0.3), G.PASSED, G.INCONCLUSIVE, 3),       # within the margins: needs explicit human approval
    (scale(0.9), G.FAILED, G.INCONCLUSIVE, 1),       # log-loss mean difference beyond its margin
    (scale(0.8), G.FAILED, G.REGRESSION, 1),         # a worse candidate
    (flip, G.FAILED, G.REGRESSION, 1),
    (None, G.FAILED, G.NO_CHANGE, 1),                # an unchanged model under a new version
])
def test_compare_outcomes_on_v2(tmp_path, champion, v2, change, result, outcome, code):
    cand = load_bundle(candidate(tmp_path, champion, "cand", change))
    report = G.compare(cand, champion, v2)
    assert (report["result"], report["outcome"], G.exit_code(report)) == (result, outcome, code)
    assert report["eval_set"]["name"] == V2 and report["eval_set"]["checksum"] == V2_CHECKSUM
    assert report["candidate"]["training_seasons"] == [2008, 2023] and report["champion"]["training_seasons"] == [2008, 2022]
    if outcome != G.NO_CHANGE:
        for metric in ("log_loss", "brier"):
            r = report["primary"][metric]
            assert r["margin"] == G.MARGINS[metric] and r["matches"] == 138 and r["ci95"][0] <= r["ci95"][1]
        assert report["bootstrap"] == {"resamples": 2000, "seed": G.BOOTSTRAP_SEED, "interval": "95% percentile",
                                       "unit": "match (paired)", "difference": "candidate minus champion"}
    assert report == G.compare(cand, champion, v2)          # deterministic


def test_cli_compare_on_v2(tmp_path, champion, capsys):
    good = candidate(tmp_path, champion, "good", scale(1.02))
    unsure = candidate(tmp_path, champion, "unsure", shift(0.3))
    worse = candidate(tmp_path, champion, "worse", flip)
    out = tmp_path / "report.json"
    assert G.main(["--candidate", str(good), "--eval-set", V2, "--report", str(out)]) == 0
    assert json.loads(out.read_text())["eval_set"]["name"] == V2
    assert G.main(["--candidate", str(unsure), "--eval-set", V2]) == 3
    assert G.main(["--candidate", str(worse), "--eval-set", V2]) == 1
    assert G.main(["--candidate", str(good)]) == 2                   # default validation-v1: in-sample, refused
    with pytest.raises(SystemExit):
        G.main(["--candidate", str(good), "--eval-set", "data/eval/validation-v2"])   # names only, no paths
    capsys.readouterr()


def test_check_champion_uses_the_default_set_for_the_current_champion():
    assert G.champion_eval_set_name(MODELS) == V1
    assert G.main(["--check-champion"]) == 0


# --- promotion through v2 (a temporary copy of models/) --------------------------------------------------

@pytest.fixture
def models(tmp_path):
    out = tmp_path / "models"
    shutil.copytree(MODELS, out)
    return out


def run(cand, models, tmp_path, **kwargs):
    return P.promote(cand, models_dir=models, report_path=tmp_path / "report.json", now=NOW, eval_set=V2, **kwargs)


def test_a_passing_2023_candidate_is_promoted_and_checked_on_v2(models, tmp_path, champion, capsys):
    cand = candidate(tmp_path / "staged", champion, "20261214-lr-good", scale(1.02))
    before = snapshot(models)
    code, report = run(cand, models, tmp_path)
    assert (code, report["label"], report["eval_set"]["name"]) == (0, "passed (non-inferior)", V2)
    record = json.loads((models / "champion.json").read_text())
    assert (record["version"], record["previous"]) == ("20261214-lr-good", CHAMPION)
    assert (record["gate"]["eval_set"], record["gate"]["eval_set_checksum"]) == (V2, V2_CHECKSUM)
    after = snapshot(models)
    assert all(after[name] == data for name, data in before.items() if name != "champion.json")   # old champion intact
    # the Jenkins check follows the set recorded in champion.json: re-compared with `previous` on v2
    assert G.champion_eval_set_name(models) == V2
    check, code = G.check_champion(models, G.load_eval_set(name=V2))
    assert code == 0 and check["outcome"] == G.NON_INFERIOR and CHAMPION in check["check"]
    assert G.main(["--check-champion", "--models-dir", str(models)]) == 0
    with pytest.raises(G.GateError, match="gated on evaluation set validation-v2"):
        G.check_champion(models, G.load_eval_set())      # never silently re-checked on another set
    capsys.readouterr()


@pytest.mark.parametrize(("change", "code"), [(flip, 1), (scale(0.8), 1), (None, 1), (scale(0.9), 1), (shift(0.3), 3)])
def test_rejected_or_unapproved_2023_candidates_change_nothing(models, tmp_path, champion, change, code):
    cand = candidate(tmp_path / "staged", champion, "20261214-lr-cand", change)
    before = snapshot(models)
    assert run(cand, models, tmp_path)[0] == code
    assert snapshot(models) == before
    assert json.loads((tmp_path / "report.json").read_text())["eval_set"]["name"] == V2   # the report is written


def test_a_2023_candidate_cannot_be_promoted_on_the_2023_set(models, tmp_path, champion):
    cand = candidate(tmp_path / "staged", champion, "20261214-lr-good", scale(1.02))
    before = snapshot(models)
    with pytest.raises(G.GateError, match="in-sample"):
        P.promote(cand, models_dir=models, report_path=tmp_path / "r.json", now=NOW)      # default validation-v1
    assert P.main([str(cand), "--models-dir", str(models), "--report", str(tmp_path / "r.json")]) == 2
    assert snapshot(models) == before


def test_an_unknown_evaluation_set_changes_nothing(models, tmp_path, champion):
    cand = candidate(tmp_path / "staged", champion, "20261214-lr-good", scale(1.02))
    before = snapshot(models)
    with pytest.raises(G.GateError, match="unknown evaluation set"):
        P.promote(cand, models_dir=models, report_path=tmp_path / "r.json", now=NOW, eval_set="validation-v3")
    assert snapshot(models) == before


def test_dry_run_on_v2_writes_nothing(models, tmp_path, champion):
    cand = candidate(tmp_path / "staged", champion, "20261214-lr-good", scale(1.02))
    before = snapshot(models)
    assert run(cand, models, tmp_path, dry_run=True)[0] == 0
    assert snapshot(models) == before


def test_an_interrupted_promotion_on_v2_leaves_the_old_champion(models, tmp_path, champion, monkeypatch):
    cand = candidate(tmp_path / "staged", champion, "20261214-lr-good", scale(1.02))
    before = snapshot(models)
    monkeypatch.setattr(P.os, "replace", lambda src, dst: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        run(cand, models, tmp_path)
    assert snapshot(models) == before
    assert not [p for p in models.iterdir() if p.name.startswith((".bundle-", ".champion-"))]


def test_a_failed_bundle_copy_on_v2_leaves_nothing(models, tmp_path, champion, monkeypatch):
    cand = candidate(tmp_path / "staged", champion, "20261214-lr-good", scale(1.02))
    before = snapshot(models)
    monkeypatch.setattr(P.shutil, "copyfile", lambda *a: (_ for _ in ()).throw(OSError("copy failed")))
    with pytest.raises(OSError, match="copy failed"):
        run(cand, models, tmp_path)
    assert snapshot(models) == before


def test_the_committed_models_directory_is_never_touched():
    """Every test above works on a copy: the committed champion pointer is still the pre-gate one."""
    record = json.loads((MODELS / "champion.json").read_text())
    assert record["version"] == CHAMPION and "gate" not in record
    assert sorted(p.name for p in MODELS.iterdir()) == [".gitkeep", CHAMPION, "README.md", "champion.json"]
