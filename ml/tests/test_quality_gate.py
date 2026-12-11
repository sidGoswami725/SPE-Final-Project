"""MLOps quality gate: frozen evaluation set, decision rules, leakage guard, first-model rule, Jenkins check.

Uses the committed frozen set (data/eval/validation-v1) and the committed champion, read only. Candidate
bundles are controlled variants of the champion's pipeline, written to temporary directories.
"""

import copy
import json
import shutil
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest

import freeze_eval_set as F
import modeling as M
import quality_gate as G
from ipl_core import FEATURE_COLUMNS
from ipl_core.model import load_bundle, load_champion

MODELS = G.REPO_ROOT / "models"
CHAMPION = "20261205-lr-3c091d5c8cc8"
PROCESSED = G.REPO_ROOT / "data" / "processed" / "states-v2"


@pytest.fixture(scope="module")
def eval_set():
    return G.load_eval_set()


@pytest.fixture(scope="module")
def champion():
    return load_champion(MODELS)


def write_variant(root: Path, base, version: str, change=None, **metadata) -> Path:
    """A bundle directory holding a modified copy of `base`'s pipeline (change(model) edits it in place)."""
    pipe = copy.deepcopy(base.pipeline)
    if change:
        change(pipe.named_steps["model"])
    out = root / version
    out.mkdir(parents=True)
    joblib.dump(pipe, out / "model.joblib")
    meta = copy.deepcopy(base.metadata)
    meta.update(version=version, model_sha256=G.M.sha256_file(out / "model.joblib"),
                reproducibility={"training_commit": "0" * 40, "code_dirty": False})
    for key, value in metadata.items():
        meta[key] = value
    (out / "metadata.json").write_text(json.dumps(meta, indent=2))
    return out


def scale(k):
    return lambda m: m.coef_.__imul__(k)


def shift(b):
    return lambda m: m.intercept_.__iadd__(b)


def flip(m):
    m.coef_ *= -1


# --- decision rules (M5-5) --------------------------------------------------------------------------

@pytest.mark.parametrize(("ci", "margin", "expected"), [
    ([-0.003, 0.003], 0.005, G.NON_INFERIOR),
    ([-0.01, 0.005], 0.005, G.NON_INFERIOR),        # hi == margin is non-inferior
    ([0.001, 0.02], 0.005, G.REGRESSION),           # whole interval above 0, beyond the margin
    ([0.0001, 0.004], 0.005, G.NON_INFERIOR),       # worse, but confidently within the margin
    ([-0.01, 0.02], 0.005, G.INCONCLUSIVE),
    ([0.0, 0.02], 0.005, G.INCONCLUSIVE),           # lo == 0 is not a clear regression
])
def test_classification(ci, margin, expected):
    assert G.classify(ci, margin) == expected


def primary(ll, br):
    """ll, br: (difference, classification)."""
    return {"log_loss": {"difference": ll[0], "margin": 0.005, "classification": ll[1]},
            "brier": {"difference": br[0], "margin": 0.002, "classification": br[1]}}


@pytest.mark.parametrize(("ll", "br", "expected"), [
    ((0.0, G.NON_INFERIOR), (0.0, G.NON_INFERIOR), (G.PASSED, G.NON_INFERIOR)),
    ((0.03, G.REGRESSION), (0.0, G.NON_INFERIOR), (G.FAILED, G.REGRESSION)),
    ((0.0, G.NON_INFERIOR), (0.01, G.REGRESSION), (G.FAILED, G.REGRESSION)),
    ((0.03, G.REGRESSION), (0.001, G.INCONCLUSIVE), (G.FAILED, G.REGRESSION)),     # a regression always fails
    ((0.004, G.INCONCLUSIVE), (0.0, G.NON_INFERIOR), (G.PASSED, G.INCONCLUSIVE)),  # within margin: passes, needs approval
    ((0.005, G.INCONCLUSIVE), (0.002, G.INCONCLUSIVE), (G.PASSED, G.INCONCLUSIVE)),
    ((0.006, G.INCONCLUSIVE), (0.0, G.NON_INFERIOR), (G.FAILED, G.INCONCLUSIVE)),
    ((0.001, G.INCONCLUSIVE), (0.0021, G.INCONCLUSIVE), (G.FAILED, G.INCONCLUSIVE)),
])
def test_decision(ll, br, expected):
    assert G.decide(primary(ll, br)) == expected


def test_exit_codes():
    def report(result, outcome):
        return {"result": result, "requires_human_approval": result == G.PASSED and outcome == G.INCONCLUSIVE}
    assert G.exit_code(report(G.PASSED, G.NON_INFERIOR)) == 0
    assert G.exit_code(report(G.FAILED, G.REGRESSION)) == 1
    assert G.exit_code(report(G.PASSED, G.INCONCLUSIVE)) == 3
    assert G.exit_code(report(G.PASSED, G.INCONCLUSIVE), approved=True) == 0
    assert G.exit_code(report(G.FAILED, G.INCONCLUSIVE), approved=True) == 1


def test_rule_parameters_are_the_approved_ones():
    assert G.MARGINS == {"log_loss": 0.005, "brier": 0.002}
    assert (G.BOOTSTRAP_RESAMPLES, G.BASE_RATE_IMPROVEMENT, G.EVAL_SEASONS) == (2000, 0.10, (2023,))


def test_bootstrap_is_deterministic():
    rng = np.random.default_rng(0)
    a = pd.DataFrame({"log_loss": rng.random(71)}, index=range(71))
    b = pd.DataFrame({"log_loss": rng.random(71)}, index=range(71))
    first = M.paired_bootstrap(a, b, "log_loss", G.BOOTSTRAP_RESAMPLES, G.BOOTSTRAP_SEED)
    assert first == M.paired_bootstrap(a, b, "log_loss", G.BOOTSTRAP_RESAMPLES, G.BOOTSTRAP_SEED)


# --- the frozen evaluation set ------------------------------------------------------------------------

def test_committed_set_is_the_2023_season(eval_set):
    d = eval_set.describe()
    assert (d["name"], d["checksum"], d["seasons"]) == ("validation-v1", G.EVAL_SET_CHECKSUM, [2023])
    assert eval_set.manifest["counts"] == {"matches": 74, "usable": 71, "undecided": 0,
                                           "excluded_by_primary_reason": {"dls_or_revised_target": 2, "no_result": 1}}
    assert (len(eval_set.rows), eval_set.rows["match_id"].nunique()) == (8428, 71)
    assert "not independent evaluation evidence" in d["purpose"]


@pytest.mark.skipif(not (PROCESSED / "validation.csv").is_file(), reason="M3 build (data/processed) not present")
def test_states_equal_the_m3_validation_rows(eval_set):
    val = M.load_split(PROCESSED, "validation")
    cols = ["match_id", *FEATURE_COLUMNS, "label"]
    pd.testing.assert_frame_equal(eval_set.rows[cols].reset_index(drop=True), val[cols].reset_index(drop=True),
                                  check_dtype=False)


def test_gate_reproduces_the_champions_recorded_2023_metrics(eval_set, champion):
    report = G.first_model(champion, eval_set)
    recorded = champion.metadata["historical_m4_results"]["validation_2023"]["match_weighted"]
    assert report["metrics"]["candidate"]["match_weighted"] == recorded      # exactly, not approximately
    assert report["metrics"]["candidate"]["n_states"] == 8428


@pytest.fixture
def set_copy(tmp_path):
    out = tmp_path / "validation-v1"
    shutil.copytree(G.EVAL_SET_DIR, out)
    return out


def rewrite_manifest(path: Path, **changes):
    manifest = json.loads((path / "manifest.json").read_text())
    manifest.update(changes)
    (path / "manifest.json").write_text(json.dumps(manifest))
    return manifest


def test_tampered_file_is_refused(set_copy):
    f = sorted(set_copy.glob("1*.json"))[0]
    f.write_bytes(f.read_bytes().replace(b'"runs"', b'"runs" ', 1))
    with pytest.raises(G.GateError, match="does not match its manifest checksum"):
        G.load_eval_set(set_copy)


def test_missing_and_extra_files_are_refused(set_copy, tmp_path):
    victim = sorted(set_copy.glob("1*.json"))[0]
    victim.rename(tmp_path / victim.name)
    with pytest.raises(G.GateError, match="missing files"):
        G.load_eval_set(set_copy)
    (tmp_path / victim.name).rename(victim)
    (set_copy / "extra.json").write_text("{}")
    with pytest.raises(G.GateError, match="unexpected files"):
        G.load_eval_set(set_copy)


def test_manifest_tampering_is_refused(set_copy):
    original = rewrite_manifest(set_copy)
    rewrite_manifest(set_copy, counts={**original["counts"], "usable": 72})
    with pytest.raises(G.GateError, match="the installed ipl_core finds"):
        G.load_eval_set(set_copy)
    rewrite_manifest(set_copy, counts=original["counts"], set_checksum="sha256:" + "0" * 64)
    with pytest.raises(G.GateError, match="the gate requires"):           # the pinned checksum
        G.load_eval_set(set_copy)
    with pytest.raises(G.GateError, match="does not match the manifest"):  # without the pin: recomputed
        G.load_eval_set(set_copy, expected_checksum=None)
    (set_copy / "manifest.json").unlink()
    with pytest.raises(G.GateError, match="no manifest.json"):
        G.load_eval_set(set_copy)


def test_a_consistently_rewritten_set_still_fails_the_pinned_checksum(set_copy):
    """Replacing a match and updating the manifest consistently cannot get past the checksum pinned in code."""
    fixture = G.REPO_ROOT / "data" / "fixtures" / "cricsheet" / "1304080.json"     # a 2022 match
    shutil.copyfile(fixture, set_copy / fixture.name)
    manifest = json.loads((set_copy / "manifest.json").read_text())
    files = {**manifest["files"], fixture.name: "sha256:" + G.sha256_hex(fixture.read_bytes())}
    hashes = {n: h.removeprefix("sha256:") for n, h in files.items()}
    rewrite_manifest(set_copy, files=files, set_checksum=G.set_checksum(hashes))
    with pytest.raises(G.GateError, match="the gate requires"):
        G.load_eval_set(set_copy)
    with pytest.raises(G.GateError, match="other seasons"):                  # and the season check catches it
        G.load_eval_set(set_copy, expected_checksum=None)


def test_freeze_refuses_an_existing_set(tmp_path):
    (tmp_path / "validation-v1").mkdir()
    with pytest.raises(SystemExit, match="never modified"):
        F.freeze(tmp_path / "validation-v1", {})


@pytest.mark.snapshot
@pytest.mark.skipif(not (G.REPO_ROOT / "data" / "raw" / "ipl_json-20261202.zip").is_file(),
                    reason="recorded Cricsheet snapshot not in data/raw/")
def test_freeze_reproduces_the_committed_set_byte_for_byte():
    from snapshot import load_manifest
    assert F.verify(G.EVAL_SET_DIR, load_manifest()) == []


# --- leakage guard ------------------------------------------------------------------------------------

@pytest.mark.parametrize("change", [
    {"training": {"seasons": [2008, 2023]}},
    {"split": {"train_until": 2023, "validation": [2023], "test": [2024, 2025]}},
    {"training": {"seasons": [2008, 2026]}},
    {"training": {}},
])
def test_bundles_trained_on_the_evaluation_seasons_are_refused(tmp_path, champion, eval_set, change):
    bad = load_bundle(write_variant(tmp_path, champion, "leaky", scale(1.02), **change))
    with pytest.raises(G.GateError, match="in-sample|training seasons"):
        G.compare(bad, champion, eval_set)
    with pytest.raises(G.GateError, match="in-sample|training seasons"):
        G.first_model(bad, eval_set)


# --- compare mode on real predictions -------------------------------------------------------------------

@pytest.mark.parametrize(("change", "result", "outcome", "code"), [
    (scale(1.02), G.PASSED, G.NON_INFERIOR, 0),
    (scale(0.9), G.PASSED, G.INCONCLUSIVE, 3),       # log-loss inconclusive within its margin: needs approval
    (shift(0.3), G.FAILED, G.INCONCLUSIVE, 1),       # inconclusive and beyond the margin
    (flip, G.FAILED, G.REGRESSION, 1),
    (None, G.FAILED, G.NO_CHANGE, 1),                # the champion's own model under a new version
])
def test_compare_outcomes(tmp_path, champion, eval_set, change, result, outcome, code):
    candidate = load_bundle(write_variant(tmp_path, champion, "candidate", change))
    report = G.compare(candidate, champion, eval_set)
    assert (report["result"], report["outcome"], G.exit_code(report)) == (result, outcome, code)
    assert report["eval_set"]["checksum"] == G.EVAL_SET_CHECKSUM
    assert report["bootstrap"]["resamples"] == 2000 and report["bootstrap"]["seed"] == G.BOOTSTRAP_SEED
    if outcome != G.NO_CHANGE:
        for metric in ("log_loss", "brier"):
            r = report["primary"][metric]
            assert r["margin"] == G.MARGINS[metric] and r["matches"] == 71 and r["ci95"][0] <= r["ci95"][1]
    assert report == G.compare(candidate, champion, eval_set)    # deterministic


def test_first_model_rule(tmp_path, champion, eval_set):
    passed = G.first_model(champion, eval_set)
    assert (passed["result"], passed["outcome"]) == (G.PASSED, G.FIRST_MODEL)
    assert passed["primary"]["log_loss"]["improvement"] == pytest.approx(0.3215, abs=1e-4)
    assert passed["primary"]["brier"]["improvement"] == pytest.approx(0.3760, abs=1e-4)

    def constant(m):                     # predicts 0.5 everywhere: about 2% better than the base rate only
        m.coef_[:] = 0
        m.intercept_[:] = 0
    weak = load_bundle(write_variant(tmp_path, champion, "constant", constant))
    failed = G.first_model(weak, eval_set)
    assert (failed["result"], failed["outcome"]) == (G.FAILED, G.BELOW_BASE_RATE)
    bad_rate = load_bundle(write_variant(tmp_path, champion, "no-rate", scale(1.02), base_rate={}))
    with pytest.raises(G.GateError, match="base_rate"):
        G.first_model(bad_rate, eval_set)


# --- Jenkins check of the committed champion --------------------------------------------------------------

def test_the_committed_champion_passes_the_jenkins_check(eval_set):
    report, code = G.check_champion(MODELS, eval_set)
    assert code == 0 and report["outcome"] == G.FIRST_MODEL and "no gate record" in report["check"]


def test_cli_check_champion_writes_a_report(tmp_path, capsys):
    out = tmp_path / "reports" / "gate.json"
    assert G.main(["--check-champion", "--report", str(out)]) == 0
    assert json.loads(out.read_text())["result"] == G.PASSED
    assert "RESULT: passed (first model" in capsys.readouterr().out


def test_cli_errors_exit_2_and_say_why(tmp_path, capsys):
    out = tmp_path / "gate.json"
    assert G.main(["--candidate", str(tmp_path / "missing"), "--report", str(out)]) == 2
    assert json.loads(out.read_text())["result"] == "error"
    assert "cannot be used" in capsys.readouterr().err


def test_cli_compare_exit_codes(tmp_path, champion):
    good = write_variant(tmp_path, champion, "good", scale(1.02))
    unsure = write_variant(tmp_path, champion, "unsure", scale(0.9))
    worse = write_variant(tmp_path, champion, "worse", flip)
    assert G.main(["--candidate", str(good)]) == 0
    assert G.main(["--candidate", str(unsure)]) == 3
    assert G.main(["--candidate", str(worse)]) == 1
    assert G.main(["--candidate", str(worse), "--champion", str(MODELS / CHAMPION)]) == 1
