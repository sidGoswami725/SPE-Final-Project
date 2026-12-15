"""MLOps quality gate: compare a candidate model bundle with the champion on a frozen evaluation set.

Usage (from the repository root):

    python ml/quality_gate.py --candidate <bundle dir> [--champion <bundle dir>] [--eval-set NAME] [--report PATH]
    python ml/quality_gate.py --candidate <bundle dir> --first-model [--eval-set NAME] [--report PATH]
    python ml/quality_gate.py --check-champion [--models-dir models] [--report PATH]      # Jenkins

Without --champion, the candidate is compared with the bundle named by models/champion.json. This script only
reads and reports: it never writes to models/. Promotion is ml/promote.py, which runs this same gate.

Rules (docs/contracts.md section 7; the approved M5-5 rule and amendment A11):

- Evaluation sets: only the frozen sets registered in EVAL_SETS, each with its seasons and its set checksum
  pinned below; every file, the file list, the seasons and the usable/excluded counts are verified before any
  score is computed. States are built with the installed ipl_core, exactly as for training.
  - validation-v1 (the default): the 74 original Cricsheet files of the 2023 season.
  - validation-v2 (A11, between-season retraining): the original Cricsheet files of the 2024 and 2025 seasons,
    for candidates trained up to 2023. These seasons were the champion's one-time M4 test set.
  Each set is a development-validation / regression set, not independent evaluation evidence (its purpose).
- --check-champion uses the set recorded in champion.json's gate record (the default set when there is none).
- Leakage: a bundle trained on any season from the evaluation set's first season onwards is refused (the gate
  would score it on its own training matches).
- Compare mode: paired match-level bootstrap of d = candidate - champion for match-weighted log-loss and Brier,
  2000 resamples, fixed seed, 95% percentile interval [lo, hi]; margins 0.005 (log-loss) and 0.002 (Brier).
  Per metric: non-inferior if hi <= margin; otherwise regression if lo > 0; otherwise inconclusive.
  Result: a regression on either metric fails; non-inferior on both passes; otherwise it passes only if every
  inconclusive metric's mean difference is <= its margin, and then needs explicit human approval.
- First-model mode (no champion; also the check of a champion promoted without a comparison): the candidate
  must beat the base-rate predictor (p from its own metadata) by at least 10% in both primary metrics.
- A candidate whose predictions on the set equal the champion's is reported as no change (never promoted).
- Accuracy, state-weighted metrics and ECE are reported and never decide.

Exit codes: 0 passed, 1 failed, 2 error (invalid set or bundle, leakage, missing files),
3 passed but inconclusive: not promoted without explicit human approval (ml/promote.py --accept-inconclusive).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

import modeling as M
from build_datasets import chronological_key
from ipl_core import FEATURE_COLUMNS
from ipl_core.match import Match
from ipl_core.model import CHAMPION_FILE, Bundle, BundleError, load_bundle, load_champion
from ipl_core.parse import parse_match
from ipl_core.states import match_states
from snapshot import REPO_ROOT

# ---- the frozen evaluation sets (each written once by ml/freeze_eval_set.py) ----
EVAL_ROOT = REPO_ROOT / "data" / "eval"


@dataclass(frozen=True)
class EvalSetSpec:
    """A registered frozen evaluation set: its directory name, seasons, pinned set checksum and purpose."""
    name: str
    seasons: tuple[int, ...]
    checksum: str
    purpose: str

    @property
    def path(self) -> Path:
        return EVAL_ROOT / self.name


EVAL_SETS = {spec.name: spec for spec in (
    EvalSetSpec(
        name="validation-v1",
        seasons=(2023,),
        checksum="sha256:e687214e8fedbea4dc5c9e3b483003c7720499a37f8083e268747d2ae0c5f042",
        purpose=("Development-validation / regression set. These are the same 2023 matches used to select the M4 "
                 "model. Gate results on this set compare a candidate with the champion operationally; they are not "
                 "independent evaluation evidence. Independent evidence for a bundle is its recorded 2024-2025 test "
                 "result, where one exists."),
    ),
    EvalSetSpec(
        name="validation-v2",
        seasons=(2024, 2025),
        checksum="sha256:b3438a548c5db9bbb53749403e232935e7c74cf9eec23413c60fe8765f035a0b",
        purpose=("Between-season retraining regression set (docs/contracts.md amendment A11): the 2024 and 2025 "
                 "seasons, for comparing a candidate trained up to 2023 with the champion trained up to 2022 on the "
                 "same matches, which neither was trained on. These seasons were the champion's one-time M4 test set "
                 "and were reported before this set existed, so gate results on it compare models operationally; "
                 "they are not independent evaluation evidence. A candidate selected with this set has no untouched "
                 "test season left: 2026 was used by the M8.2 evaluation and the M8.2.1 adaptation experiment."),
    ),
)}
DEFAULT_EVAL_SET = "validation-v1"     # unchanged default: the set the current champion's check uses

# The default set under its original names (used by the tests, ml/train_candidate.py and older reports).
EVAL_SET_NAME = DEFAULT_EVAL_SET
EVAL_SET_DIR = EVAL_SETS[DEFAULT_EVAL_SET].path
EVAL_SEASONS = EVAL_SETS[DEFAULT_EVAL_SET].seasons
EVAL_SET_CHECKSUM = EVAL_SETS[DEFAULT_EVAL_SET].checksum
PURPOSE = EVAL_SETS[DEFAULT_EVAL_SET].purpose
MANIFEST_FILE, README_FILE = "manifest.json", "README.md"
PINNED = "pinned"                      # load_eval_set: use the checksum pinned for the set


# ---- the approved rule (docs/contracts.md section 7, M5-5); none of these values is tuned here ----
PRIMARY_METRICS = ("log_loss", "brier")
MARGINS = {"log_loss": 0.005, "brier": 0.002}
BOOTSTRAP_RESAMPLES = 2000
BOOTSTRAP_SEED = 20261205              # the project seed (configs/m4.yaml), recorded in every report
BASE_RATE_IMPROVEMENT = 0.10          # first-model / reset mode: at least 10% better than the base rate
EQUIVALENCE_TOLERANCE = 1e-12         # numerical noise: predictions this close are the same model

PASSED, FAILED = "passed", "failed"
NON_INFERIOR, REGRESSION, INCONCLUSIVE = "non_inferior", "regression", "inconclusive"
NO_CHANGE, FIRST_MODEL, BELOW_BASE_RATE = "no_change", "first_model", "below_base_rate"
EXIT_PASSED, EXIT_FAILED, EXIT_ERROR, EXIT_NEEDS_APPROVAL = 0, 1, 2, 3


class GateError(Exception):
    """The gate cannot decide: invalid evaluation set or bundle, leakage, or missing files (exit code 2)."""


# --------------------------------------------------------------------------------------------------
# Evaluation set
# --------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class EvalSet:
    path: Path
    checksum: str
    manifest: dict
    rows: pd.DataFrame          # match_id, FEATURE_COLUMNS, label: every non-terminal state of every usable match
    spec: EvalSetSpec = EVAL_SETS[DEFAULT_EVAL_SET]

    @property
    def seasons(self) -> tuple[int, ...]:
        return self.spec.seasons

    def describe(self) -> dict:
        return {"name": self.manifest["eval_set"], "checksum": self.checksum, "seasons": self.manifest["seasons"],
                "matches": self.manifest["counts"]["matches"], "usable_matches": self.manifest["counts"]["usable"],
                "states": int(len(self.rows)), "purpose": self.spec.purpose}


def eval_set_spec(name: str) -> EvalSetSpec:
    """The registered set `name`; an unregistered name is an error (an unpinned set never decides anything)."""
    try:
        return EVAL_SETS[name]
    except (KeyError, TypeError):
        raise GateError(f"unknown evaluation set {name!r}; registered frozen sets: {sorted(EVAL_SETS)}") from None


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def set_checksum(file_hashes: dict[str, str]) -> str:
    """SHA-256 over sorted lines '<file name> <file sha256 hex>\\n' (the snapshot's contents-checksum method)."""
    lines = "".join(f"{name} {h}\n" for name, h in sorted(file_hashes.items()))
    return "sha256:" + sha256_hex(lines.encode())


def summarise(matches: list[Match]) -> dict:
    """Usable / undecided / excluded counts by primary reason, as the installed ipl_core decides them."""
    excluded: Counter = Counter()
    usable = undecided = 0
    for m in matches:
        if m.excluded_reason is not None:
            excluded[m.excluded_reason] += 1
        elif match_states(m)[-1].label is None:
            undecided += 1
        else:
            usable += 1
    return {"matches": len(matches), "usable": usable, "undecided": undecided,
            "excluded_by_primary_reason": dict(sorted(excluded.items()))}


def state_rows(matches: list[Match]) -> pd.DataFrame:
    """The evaluation rows, built exactly like ml/build_datasets.py builds a split's CSV (validation.csv for
    validation-v1, test.csv for validation-v2): chronological, every state of a usable, decided match except
    its terminal state."""
    rows = []
    for m in sorted(matches, key=chronological_key):
        if m.excluded_reason is not None:
            continue
        states = match_states(m)
        if states[-1].label is None:
            continue
        rows.extend({"match_id": m.match_id, **s.features(), "label": s.label} for s in states[:-1])
    return pd.DataFrame(rows, columns=["match_id", *FEATURE_COLUMNS, "label"])


def load_eval_set(path: Path | None = None, expected_checksum: str | None = PINNED, *,
                  name: str = DEFAULT_EVAL_SET) -> EvalSet:
    """Verify the registered frozen set `name` (pinned checksum, every file, file list, seasons, counts) and
    build its states. `path` defaults to the set's directory; `expected_checksum` to its pinned checksum (None
    skips only the pin, for tests of the other checks)."""
    spec = eval_set_spec(name)
    path = spec.path if path is None else Path(path)
    if expected_checksum == PINNED:
        expected_checksum = spec.checksum
    try:
        manifest = json.loads((path / MANIFEST_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise GateError(f"evaluation set {path} has no {MANIFEST_FILE}") from None
    except (OSError, ValueError) as exc:
        raise GateError(f"{path / MANIFEST_FILE} is not valid JSON: {exc}") from exc
    try:
        expected_files, recorded_checksum = dict(manifest["files"]), manifest["set_checksum"]
        recorded_counts, seasons = manifest["counts"], manifest["seasons"]
    except (KeyError, TypeError, ValueError) as exc:
        raise GateError(f"{path / MANIFEST_FILE} is incomplete: {exc!r}") from exc
    if expected_checksum is not None and recorded_checksum != expected_checksum:
        raise GateError(f"evaluation set {path} has checksum {recorded_checksum}, the gate requires "
                        f"{expected_checksum}; the frozen set is never modified (a new set needs a new name)")
    if manifest.get("eval_set") != spec.name:
        raise GateError(f"evaluation set {path} is named {manifest.get('eval_set')!r} in its manifest, "
                        f"expected {spec.name!r}")
    if list(seasons) != list(spec.seasons):
        raise GateError(f"evaluation set {path} covers seasons {seasons}, the gate uses {list(spec.seasons)} "
                        f"for {spec.name}")

    on_disk = {p.name for p in path.iterdir() if p.name not in (MANIFEST_FILE, README_FILE)}
    missing, extra = sorted(set(expected_files) - on_disk), sorted(on_disk - set(expected_files))
    if missing or extra:
        raise GateError(f"evaluation set {path}: missing files {missing[:5]}, unexpected files {extra[:5]}")
    hashes, matches = {}, []
    for name in sorted(expected_files):
        data = (path / name).read_bytes()
        hashes[name] = sha256_hex(data)
        if f"sha256:{hashes[name]}" != expected_files[name]:
            raise GateError(f"evaluation set file {name} does not match its manifest checksum")
        try:
            matches.append(parse_match(json.loads(data), Path(name).stem))
        except ValueError as exc:
            raise GateError(f"evaluation set file {name} cannot be parsed: {exc}") from exc
    checksum = set_checksum(hashes)
    if checksum != recorded_checksum:
        raise GateError(f"evaluation set {path}: set checksum {checksum} does not match the manifest")
    off_season = sorted(m.match_id for m in matches if m.season not in spec.seasons)
    if off_season:
        raise GateError(f"evaluation set {path} holds matches from other seasons: {off_season[:5]}")
    counts = summarise(matches)
    if counts != recorded_counts:
        raise GateError(f"evaluation set {path}: the installed ipl_core finds {counts}, the manifest records "
                        f"{recorded_counts}. ipl_core changed its rules; that needs a contract change, not a "
                        "silently re-based gate")
    return EvalSet(path=path, checksum=checksum, manifest=manifest, rows=state_rows(matches), spec=spec)


# --------------------------------------------------------------------------------------------------
# Bundles
# --------------------------------------------------------------------------------------------------

def load(path: Path) -> Bundle:
    try:
        return load_bundle(path)
    except BundleError as exc:
        raise GateError(f"bundle {path} cannot be used: {exc}") from exc


def check_no_leakage(bundle: Bundle, eval_seasons: tuple[int, ...] = EVAL_SEASONS) -> None:
    """Refuse a bundle trained on any season from the evaluation set's first season onwards: the gate would score
    it on its own training matches (or on matches older than some it trained on)."""
    training, split = bundle.metadata.get("training"), bundle.metadata.get("split")
    try:
        last = int(training["seasons"][1])
        train_until = int(split["train_until"])
    except (KeyError, IndexError, TypeError, ValueError):
        raise GateError(f"bundle {bundle.version} does not record its training seasons "
                        "(training.seasons, split.train_until); the gate cannot rule out leakage") from None
    if max(last, train_until) >= min(eval_seasons):
        raise GateError(f"bundle {bundle.version} was trained on seasons up to {max(last, train_until)}; the "
                        f"gate evaluates {list(eval_seasons)}, so its result would be in-sample. Not gated.")


def predict(bundle: Bundle, rows: pd.DataFrame) -> np.ndarray:
    """P(chasing team wins) for every row, through the same Bundle.predict_proba the backend uses."""
    try:
        return np.asarray(bundle.predict_proba(rows[list(FEATURE_COLUMNS)].to_dict("records")), dtype=float)
    except (BundleError, ValueError) as exc:
        raise GateError(f"bundle {bundle.version} failed to predict the evaluation set: {exc}") from exc


def describe(bundle: Bundle) -> dict:
    return {"version": bundle.version, "algorithm": bundle.algorithm,
            "model_sha256": bundle.metadata["model_sha256"],
            "training_seasons": bundle.metadata.get("training", {}).get("seasons")}


def metric_summary(rows: pd.DataFrame, probs: np.ndarray) -> dict:
    m = M.metrics(rows, probs)
    return {k: m[k] for k in ("match_weighted", "state_weighted", "ece", "n_matches", "n_states")}


# --------------------------------------------------------------------------------------------------
# Decision rules
# --------------------------------------------------------------------------------------------------

def classify(ci95: list[float], margin: float) -> str:
    lo, hi = ci95
    if hi <= margin:
        return NON_INFERIOR
    if lo > 0:
        return REGRESSION
    return INCONCLUSIVE


def decide(primary: dict[str, dict]) -> tuple[str, str]:
    """(result, outcome) from the per-metric classifications (M5-5, option 1)."""
    classes = [primary[m]["classification"] for m in PRIMARY_METRICS]
    if REGRESSION in classes:
        return FAILED, REGRESSION
    if all(c == NON_INFERIOR for c in classes):
        return PASSED, NON_INFERIOR
    within = all(primary[m]["difference"] <= primary[m]["margin"]
                 for m in PRIMARY_METRICS if primary[m]["classification"] == INCONCLUSIVE)
    return (PASSED if within else FAILED), INCONCLUSIVE


LABELS = {(PASSED, NON_INFERIOR): "passed (non-inferior)", (PASSED, INCONCLUSIVE): "passed (inconclusive)",
          (FAILED, REGRESSION): "failed (regression)", (FAILED, INCONCLUSIVE): "failed (inconclusive)",
          (FAILED, NO_CHANGE): "failed (no change: same predictions as the champion)",
          (PASSED, FIRST_MODEL): "passed (first model: beats the base rate)",
          (FAILED, BELOW_BASE_RATE): "failed (first model: not 10% better than the base rate)"}


def _report(mode: str, eval_set: EvalSet, candidate: Bundle, result: str, outcome: str, **extra) -> dict:
    return {
        "gate": "IPL win-probability quality gate (docs/contracts.md section 7)",
        "mode": mode,
        "result": result,
        "outcome": outcome,
        "label": LABELS[(result, outcome)],
        "requires_human_approval": result == PASSED and outcome == INCONCLUSIVE,
        "eval_set": eval_set.describe(),
        "candidate": describe(candidate),
        **extra,
    }


def compare(candidate: Bundle, champion: Bundle, eval_set: EvalSet, *, resamples: int = BOOTSTRAP_RESAMPLES,
            seed: int = BOOTSTRAP_SEED) -> dict:
    """Compare mode: the candidate against the champion on the same matches."""
    for bundle in (candidate, champion):
        check_no_leakage(bundle, eval_set.seasons)
    rows = eval_set.rows
    p_cand, p_champ = predict(candidate, rows), predict(champion, rows)
    extra = {"champion": describe(champion),
             "bootstrap": {"resamples": resamples, "seed": seed, "interval": "95% percentile",
                           "unit": "match (paired)", "difference": "candidate minus champion"},
             "metrics": {"candidate": metric_summary(rows, p_cand), "champion": metric_summary(rows, p_champ)}}
    max_diff = float(np.max(np.abs(p_cand - p_champ)))
    extra["max_abs_prediction_difference"] = max_diff
    if max_diff <= EQUIVALENCE_TOLERANCE:
        return _report("compare", eval_set, candidate, FAILED, NO_CHANGE, **extra)
    cand_pm, champ_pm = M.per_match_frame(rows, p_cand), M.per_match_frame(rows, p_champ)
    primary = {}
    for metric in PRIMARY_METRICS:
        b = M.paired_bootstrap(cand_pm, champ_pm, metric, resamples, seed)
        primary[metric] = {"difference": b["difference"], "ci95": b["ci95"], "margin": MARGINS[metric],
                           "classification": classify(b["ci95"], MARGINS[metric]), "matches": b["matches"]}
    result, outcome = decide(primary)
    return _report("compare", eval_set, candidate, result, outcome, primary=primary, **extra)


def first_model(candidate: Bundle, eval_set: EvalSet, *, resamples: int = BOOTSTRAP_RESAMPLES,
                seed: int = BOOTSTRAP_SEED, mode: str = "first_model") -> dict:
    """First-model (and reset) mode: at least 10% better than the base-rate predictor in both primary metrics."""
    check_no_leakage(candidate, eval_set.seasons)
    try:
        p = float(candidate.metadata["base_rate"]["p"])
    except (KeyError, TypeError, ValueError):
        raise GateError(f"bundle {candidate.version} records no base_rate.p (needed for the first-model rule)") from None
    if not (math.isfinite(p) and 0.0 < p < 1.0):
        raise GateError(f"bundle {candidate.version} records an invalid base rate {p!r}")
    rows = eval_set.rows
    p_cand, p_base = predict(candidate, rows), np.full(len(rows), p)
    mc, mb = metric_summary(rows, p_cand), metric_summary(rows, p_base)
    cand_pm, base_pm = M.per_match_frame(rows, p_cand), M.per_match_frame(rows, p_base)
    primary = {}
    for metric in PRIMARY_METRICS:
        c, b = mc["match_weighted"][metric], mb["match_weighted"][metric]
        improvement = 1.0 - c / b
        boot = M.paired_bootstrap(cand_pm, base_pm, metric, resamples, seed)
        primary[metric] = {"candidate": c, "base_rate": b, "improvement": improvement,
                           "required_improvement": BASE_RATE_IMPROVEMENT,
                           "passes": bool(improvement >= BASE_RATE_IMPROVEMENT),
                           "bootstrap_vs_base_rate (information only)": {"difference": boot["difference"],
                                                                         "ci95": boot["ci95"]}}
    passed = all(primary[m]["passes"] for m in PRIMARY_METRICS)
    return _report(mode, eval_set, candidate, PASSED if passed else FAILED,
                   FIRST_MODEL if passed else BELOW_BASE_RATE, primary=primary,
                   base_rate={"p": p, "source": "candidate metadata base_rate (its training matches)"},
                   bootstrap={"resamples": resamples, "seed": seed, "interval": "95% percentile"},
                   metrics={"candidate": mc, "base_rate": mb})


def exit_code(report: dict, *, approved: bool = False) -> int:
    if report["result"] != PASSED:
        return EXIT_FAILED
    if report["requires_human_approval"] and not approved:
        return EXIT_NEEDS_APPROVAL
    return EXIT_PASSED


# --------------------------------------------------------------------------------------------------
# Jenkins: verify the committed champion
# --------------------------------------------------------------------------------------------------

def champion_eval_set_name(models_dir: Path) -> str:
    """The evaluation set the committed champion was gated on: its gate record's `eval_set`, or the default set
    when there is no gate record (a champion set before the gate existed). check_champion verifies the rest."""
    try:
        gate = json.loads((models_dir / CHAMPION_FILE).read_text(encoding="utf-8")).get("gate")
    except (OSError, ValueError, AttributeError):
        return DEFAULT_EVAL_SET          # check_champion reports the unreadable pointer
    if isinstance(gate, dict) and "eval_set" in gate:
        return gate["eval_set"]
    return DEFAULT_EVAL_SET


def check_champion(models_dir: Path, eval_set: EvalSet) -> tuple[dict, int]:
    """Re-run the gate that admitted the committed champion; any mismatch fails the build before deployment.

    - champion.json records a compare-mode promotion: the champion is compared again with `previous` (which
      must still be in models/), and must pass with the recorded outcome; an inconclusive pass must record the
      human approval.
    - first-model or reset promotion, or a champion set before this gate existed (no `gate` record): the
      first-model rule (10% better than the base rate).
    """
    pointer = models_dir / CHAMPION_FILE
    try:
        record = json.loads(pointer.read_text(encoding="utf-8"))
        champion = load_champion(models_dir)
    except FileNotFoundError:
        raise GateError(f"{pointer} not found") from None
    except (OSError, ValueError, BundleError) as exc:
        raise GateError(f"the champion named by {pointer} cannot be used: {exc}") from exc
    gate = record.get("gate")
    if gate is None:
        report = first_model(champion, eval_set)
        report["check"] = ("champion.json has no gate record (set before the quality gate existed): "
                           "the first-model rule was applied")
        return report, exit_code(report)
    if not isinstance(gate, dict) or gate.get("result") != PASSED:
        raise GateError(f"{pointer}: invalid gate record {gate!r}")
    if gate.get("eval_set_checksum") != eval_set.checksum or gate.get("eval_set", eval_set.spec.name) != eval_set.spec.name:
        raise GateError(f"{pointer}: the champion was gated on evaluation set {gate.get('eval_set')} "
                        f"({gate.get('eval_set_checksum')}), this gate uses {eval_set.spec.name} ({eval_set.checksum})")
    recorded_report = models_dir / champion.version / str(gate.get("report", ""))
    if gate.get("report_sha256") and (not recorded_report.is_file()
                                       or "sha256:" + sha256_hex(recorded_report.read_bytes()) != gate["report_sha256"]):
        raise GateError(f"{pointer}: the recorded gate report {recorded_report} is missing or does not match "
                        "report_sha256")
    mode = gate.get("mode")
    if mode in ("first_model", "reset"):
        report = first_model(champion, eval_set, mode=mode)
        return report, exit_code(report)
    if mode != "compare":
        raise GateError(f"{pointer}: unknown gate mode {mode!r}")
    previous = record.get("previous")
    if not isinstance(previous, str) or not previous or Path(previous).name != previous:
        raise GateError(f"{pointer}: a compare-mode promotion must name the previous champion")
    report = compare(champion, load(models_dir / previous), eval_set)
    report["check"] = f"champion {champion.version} re-compared with the previous champion {previous}"
    if report["outcome"] != gate.get("outcome"):
        report["result"] = FAILED
        report["check"] += f"; outcome {report['outcome']} differs from the recorded {gate.get('outcome')!r}"
        return report, EXIT_FAILED
    return report, exit_code(report, approved=bool(gate.get("human_approval")))


# --------------------------------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------------------------------

def report_bytes(report: dict) -> bytes:
    return (json.dumps(report, indent=2, sort_keys=False) + "\n").encode("utf-8")


def print_summary(report: dict) -> None:
    cand = report["candidate"]["version"]
    other = report.get("champion", {}).get("version", "base rate")
    print(f"quality gate ({report['mode']}): {cand} vs {other} on {report['eval_set']['name']} "
          f"({report['eval_set']['usable_matches']} matches, {report['eval_set']['states']} states)")
    for metric, r in report.get("primary", {}).items():
        if "ci95" in r:
            print(f"  {metric:8s} difference {r['difference']:+.5f}  95% CI [{r['ci95'][0]:+.5f}, {r['ci95'][1]:+.5f}]"
                  f"  margin {r['margin']}  -> {r['classification']}")
        else:
            print(f"  {metric:8s} {r['candidate']:.5f} vs base rate {r['base_rate']:.5f}: "
                  f"{r['improvement']:.1%} better (needs {r['required_improvement']:.0%})")
    if "check" in report:
        print(f"  {report['check']}")
    print(f"RESULT: {report['label']}"
          + ("  (needs explicit human approval: ml/promote.py --accept-inconclusive)"
             if report["requires_human_approval"] else ""))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--candidate", type=Path, help="candidate bundle directory")
    what.add_argument("--check-champion", action="store_true", help="verify the committed champion (Jenkins)")
    parser.add_argument("--champion", type=Path, help="champion bundle directory (default: models/champion.json)")
    parser.add_argument("--first-model", action="store_true", help="compare with the base rate instead")
    parser.add_argument("--models-dir", type=Path, default=REPO_ROOT / "models")
    parser.add_argument("--eval-set", choices=sorted(EVAL_SETS), metavar="NAME",
                        help=f"registered frozen evaluation set: {', '.join(sorted(EVAL_SETS))} (default "
                             f"{DEFAULT_EVAL_SET}; with --check-champion, the set recorded in champion.json)")
    parser.add_argument("--report", type=Path, help="write the JSON report here")
    args = parser.parse_args(argv)
    try:
        name = args.eval_set or (champion_eval_set_name(args.models_dir) if args.check_champion else DEFAULT_EVAL_SET)
        eval_set = load_eval_set(name=name)
        if args.check_champion:
            report, code = check_champion(args.models_dir, eval_set)
        else:
            candidate = load(args.candidate)
            if args.first_model:
                report = first_model(candidate, eval_set)
            else:
                try:
                    champion = load_bundle(args.champion) if args.champion else load_champion(args.models_dir)
                except BundleError as exc:
                    raise GateError(f"the champion cannot be loaded ({exc}). A reset is never automatic: it needs "
                                    "an explicit reset PR (docs/contracts.md section 7)") from exc
                report = compare(candidate, champion, eval_set)
            code = exit_code(report)
    except GateError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_bytes(report_bytes({"result": "error", "error": str(exc)}))
        return EXIT_ERROR
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_bytes(report_bytes(report))
    print_summary(report)
    return code


if __name__ == "__main__":
    sys.exit(main())
