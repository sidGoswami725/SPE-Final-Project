"""Packaging the M4 model as a bundle (ml/package_bundle.py), in temporary directories.

Needs the local, gitignored M4 outputs; skipped where they are absent (e.g. CI).
"""

import hashlib
import json
from pathlib import Path

import pytest

pytest.importorskip("sklearn")

import package_bundle as P  # noqa: E402
from ipl_core.model import load_bundle, load_champion  # noqa: E402

pytestmark = pytest.mark.skipif(not (P.SOURCE_DIR / "selection.json").is_file(),
                                reason="M4 outputs (ml/outputs/m4/) not present")


def tree_digest(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def test_package_copies_the_exact_model_and_never_touches_the_m4_outputs(tmp_path):
    before = tree_digest(P.SOURCE_DIR)
    target = P.package(models_dir=tmp_path)
    assert target.name == "20261205-lr-3c091d5c8cc8"
    assert (target / "model.joblib").read_bytes() == (P.SOURCE_DIR / "models" / "logistic_regression.joblib").read_bytes()
    meta = json.loads((target / "metadata.json").read_text())
    assert meta["model_sha256"] == P.EXPECTED_SHA256
    assert meta["training"]["seasons"] == [2008, 2022] and meta["libraries"]["required"].keys() == {
        "numpy", "pandas", "scikit-learn", "joblib"}
    assert meta["historical_m4_results"]["test_2024_2025"]["n_matches"] == 138
    assert load_bundle(target).version == target.name
    assert tree_digest(P.SOURCE_DIR) == before
    assert not list(tmp_path.glob(".bundle-*"))               # no temporary directory left behind


def test_existing_bundle_is_never_overwritten(tmp_path):
    target = P.package(models_dir=tmp_path)
    original = tree_digest(target)
    with pytest.raises(SystemExit, match="already exists"):
        P.package(models_dir=tmp_path)
    assert tree_digest(target) == original


def test_unexpected_checksum_stops_packaging(tmp_path):
    with pytest.raises(SystemExit, match="expected sha256:0000"):
        P.package(models_dir=tmp_path, expected_sha="sha256:" + "0" * 64)
    assert not any(tmp_path.iterdir())


def test_champion_pointer_records_previous_and_survives_a_failed_update(tmp_path):
    first = P.package(models_dir=tmp_path).name
    P.set_champion(tmp_path, first)
    assert load_champion(tmp_path).version == first
    pointer = tmp_path / "champion.json"
    assert json.loads(pointer.read_text())["previous"] is None
    saved = pointer.read_bytes()
    with pytest.raises(Exception):
        P.set_champion(tmp_path, "no-such-bundle")             # refused: the bundle does not load
    assert pointer.read_bytes() == saved and not list(tmp_path.glob(".champion-*"))
    P.set_champion(tmp_path, first)
    assert json.loads(pointer.read_text())["previous"] == first
