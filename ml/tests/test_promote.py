"""Promotion: only a passing candidate becomes champion, atomically; every failure leaves models/ untouched.

Every test works on a temporary copy of models/; the committed champion is only read.
"""

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

import promote as P
import quality_gate as G
from ipl_core.model import load_champion
from test_quality_gate import CHAMPION, MODELS, flip, scale, shift, write_variant

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def models(tmp_path):
    out = tmp_path / "models"
    shutil.copytree(MODELS, out)
    return out


@pytest.fixture
def staged(tmp_path):
    return tmp_path / "candidates"


@pytest.fixture(scope="module")
def champion():
    return load_champion(MODELS)


def snapshot(directory: Path) -> dict:
    return {str(p.relative_to(directory)): p.read_bytes() for p in sorted(directory.rglob("*")) if p.is_file()}


def run(candidate, models, tmp_path, **kwargs):
    return P.promote(candidate, models_dir=models, report_path=tmp_path / "report.json", now=NOW, **kwargs)


def test_a_non_inferior_candidate_is_promoted(models, staged, tmp_path, champion):
    cand = write_variant(staged, champion, "20261211-lr-good", scale(1.02))
    before = snapshot(models)
    code, report = run(cand, models, tmp_path)
    assert (code, report["label"]) == (0, "passed (non-inferior)")

    record = json.loads((models / "champion.json").read_text())
    assert record["version"] == "20261211-lr-good" and record["previous"] == CHAMPION
    assert record["promoted_at"] == "2026-12-11T12:00:00Z"
    gate = record["gate"]
    assert (gate["mode"], gate["result"], gate["outcome"], gate["human_approval"]) == ("compare", "passed", "non_inferior", False)
    assert gate["eval_set_checksum"] == G.EVAL_SET_CHECKSUM
    report_file = models / "20261211-lr-good" / "gate-report.json"
    assert gate["report_sha256"] == "sha256:" + G.sha256_hex(report_file.read_bytes())
    assert report_file.read_bytes() == (tmp_path / "report.json").read_bytes()

    after = snapshot(models)
    for name, data in before.items():                 # the old champion and its bundle are untouched
        if name != "champion.json":
            assert after[name] == data
    assert load_champion(models).version == "20261211-lr-good"
    assert not [p for p in models.iterdir() if p.name.startswith((".bundle-", ".champion-"))]     # no temporary leftovers

    # the Jenkins check accepts the promoted champion: re-compared with `previous`, same outcome
    check, code = G.check_champion(models, G.load_eval_set())
    assert code == 0 and check["outcome"] == G.NON_INFERIOR and CHAMPION in check["check"]


@pytest.mark.parametrize(("change", "code", "label"), [
    (flip, 1, "failed (regression)"),
    (shift(0.3), 1, "failed (inconclusive)"),
    (None, 1, "failed (no change: same predictions as the champion)"),
    (scale(0.9), 3, "passed (inconclusive)"),        # needs explicit human approval
])
def test_rejected_or_unapproved_candidates_change_nothing(models, staged, tmp_path, champion, change, code, label):
    cand = write_variant(staged, champion, "20261211-lr-cand", change)
    before = snapshot(models)
    got, report = run(cand, models, tmp_path)
    assert (got, report["label"]) == (code, label)
    assert snapshot(models) == before
    assert json.loads((tmp_path / "report.json").read_text())["label"] == label    # the report is always written


def test_an_inconclusive_pass_is_promoted_only_with_explicit_approval(models, staged, tmp_path, champion):
    cand = write_variant(staged, champion, "20261211-lr-unsure", scale(0.9))
    code, _ = run(cand, models, tmp_path, accept_inconclusive=True)
    assert code == 0
    record = json.loads((models / "champion.json").read_text())
    assert (record["version"], record["gate"]["outcome"], record["gate"]["human_approval"]) == \
        ("20261211-lr-unsure", "inconclusive", True)
    eval_set = G.load_eval_set()
    assert G.check_champion(models, eval_set)[1] == 0
    record["gate"]["human_approval"] = False          # an inconclusive champion without the approval fails the check
    (models / "champion.json").write_text(json.dumps(record))
    assert G.check_champion(models, eval_set)[1] != 0


def test_approval_never_rescues_a_failed_candidate(models, staged, tmp_path, champion):
    cand = write_variant(staged, champion, "20261211-lr-worse", flip)
    before = snapshot(models)
    assert run(cand, models, tmp_path, accept_inconclusive=True)[0] == 1
    assert snapshot(models) == before


def test_dry_run_writes_nothing(models, staged, tmp_path, champion):
    cand = write_variant(staged, champion, "20261211-lr-good", scale(1.02))
    before = snapshot(models)
    code, report = run(cand, models, tmp_path, dry_run=True)
    assert code == 0 and report["result"] == G.PASSED
    assert snapshot(models) == before


def test_first_model_mode_when_there_is_no_champion(models, staged, tmp_path, champion):
    (models / "champion.json").unlink()
    cand = write_variant(staged, champion, "20261211-lr-first", scale(1.02))
    code, report = run(cand, models, tmp_path)
    assert (code, report["mode"]) == (0, "first_model")
    record = json.loads((models / "champion.json").read_text())
    assert (record["previous"], record["gate"]["outcome"]) == (None, G.FIRST_MODEL)
    assert G.check_champion(models, G.load_eval_set())[1] == 0


# --- errors: nothing changes -------------------------------------------------------------------------------

def corrupt_model(path: Path) -> None:
    data = bytearray((path / "model.joblib").read_bytes())
    data[len(data) // 2] ^= 0xFF
    (path / "model.joblib").write_bytes(bytes(data))


@pytest.mark.parametrize("damage", ["model_bytes", "metadata_missing", "metadata_invalid", "model_missing",
                                    "dirty_code", "no_commit", "leakage"])
def test_invalid_candidates_are_errors(models, staged, tmp_path, champion, damage):
    extra = {}
    if damage == "dirty_code":
        extra["reproducibility"] = {"training_commit": "0" * 40, "code_dirty": True}
    if damage == "no_commit":
        extra["reproducibility"] = {"training_commit": None, "code_dirty": None}
    if damage == "leakage":
        extra["training"] = {**champion.metadata["training"], "seasons": [2008, 2023]}
    cand = write_variant(staged, champion, "20261211-lr-bad", scale(1.02), **extra)
    if damage == "model_bytes":
        corrupt_model(cand)
    elif damage == "metadata_missing":
        (cand / "metadata.json").unlink()
    elif damage == "metadata_invalid":
        (cand / "metadata.json").write_text("{not json")
    elif damage == "model_missing":
        (cand / "model.joblib").unlink()
    before = snapshot(models)
    with pytest.raises(G.GateError):
        run(cand, models, tmp_path)
    assert snapshot(models) == before
    assert P.main([str(cand), "--models-dir", str(models), "--report", str(tmp_path / "r.json")]) == 2
    assert snapshot(models) == before


def test_a_dirty_candidate_may_still_be_dry_run(models, staged, tmp_path, champion):
    cand = write_variant(staged, champion, "20261211-lr-dirty", scale(1.02),
                         reproducibility={"training_commit": "0" * 40, "code_dirty": True})
    assert run(cand, models, tmp_path, dry_run=True)[0] == 0


def test_an_unloadable_champion_is_an_error_not_a_reset(models, staged, tmp_path, champion):
    corrupt_model(models / CHAMPION)
    cand = write_variant(staged, champion, "20261211-lr-good", scale(1.02))
    before = snapshot(models)
    with pytest.raises(G.GateError, match="reset is never automatic"):
        run(cand, models, tmp_path)
    assert snapshot(models) == before


def test_an_existing_bundle_is_never_overwritten(models, staged, tmp_path, champion):
    cand = write_variant(staged, champion, "20261211-lr-good", scale(1.02))
    (models / "20261211-lr-good").mkdir()
    (models / "20261211-lr-good" / "keep.txt").write_text("existing")
    before = snapshot(models)
    with pytest.raises(G.GateError, match="never overwritten"):
        run(cand, models, tmp_path)
    assert snapshot(models) == before


def test_a_failed_pointer_write_leaves_the_old_champion_in_place(models, staged, tmp_path, champion, monkeypatch):
    cand = write_variant(staged, champion, "20261211-lr-good", scale(1.02))
    before = snapshot(models)

    def broken_replace(src, dst):
        raise OSError("disk full")
    monkeypatch.setattr(P.os, "replace", broken_replace)
    with pytest.raises(OSError, match="disk full"):
        run(cand, models, tmp_path)
    assert snapshot(models) == before                  # no new bundle, champion.json byte-identical
    assert not [p for p in models.iterdir() if p.name.startswith((".bundle-", ".champion-"))]


def test_a_failed_bundle_copy_leaves_nothing(models, staged, tmp_path, champion, monkeypatch):
    cand = write_variant(staged, champion, "20261211-lr-good", scale(1.02))
    before = snapshot(models)
    monkeypatch.setattr(P.shutil, "copyfile", lambda *a: (_ for _ in ()).throw(OSError("copy failed")))
    with pytest.raises(OSError, match="copy failed"):
        run(cand, models, tmp_path)
    assert snapshot(models) == before
