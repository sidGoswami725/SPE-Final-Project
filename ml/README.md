# ml/

Data and training tooling for the IPL Live Win Predictor. It runs on the training machine; the backend
does not use it. Cricket logic and features live in `ipl_core`, so these scripts never recompute them.

| Script | Milestone | Purpose |
|---|---|---|
| `download_data.py` | M1 | Fetch the Cricsheet snapshot named in `data/manifest.yaml` and verify its checksums (`--record` takes a new snapshot) |
| `inspect_data.py` | M1 | Independent inspection of the raw data → `ml/reports/data-inspection.md` |
| `build_datasets.py` | M3 | Chase match-state datasets → `data/processed/states-v2/`, plus `ml/reports/dataset-report.md` |
| `validate_datasets.py` | M3 | Checks a built dataset against the raw JSON (also run by `build_datasets.py`) |
| `dataset_report.py`, `snapshot.py` | M3 | Report writer; checksum-verified archive reader |
| `train_models.py` | M4 | Grid search (train only), selection on 2023 validation, frozen `selection.json`, validation report |
| `evaluate_test.py` | M4 | One-time evaluation of the frozen selection on 2024–2025 test (`--reproduce` re-checks it) |
| `modeling.py`, `model_report.py` | M4 | Guarded data loading, Pipelines, weights, analyses; plots and report tables |
| `configs/m4.yaml` | M4 | The M4 experiment: seed, grids, weighting experiment, analysis groups |
| `package_bundle.py` | M5 | Package the frozen M4 model (byte copy, checksum-verified) as `models/<version>/`; `--set-champion` updates `models/champion.json` |
| `evaluate_holdout.py` | M8.2 | One-time evaluation of the champion on the 2026 season (`--reproduce` re-checks it; `--write-report` re-renders the report from the record) |
| `freeze_eval_set.py` | Task 5, A11 | Run once per set: copy the original files of a registered set's seasons into `data/eval/<name>/` with a checksummed manifest: `validation-v1` (2023, 74 files), `validation-v2` (2024–2025, 145 files) (`--verify` rebuilds it byte for byte) |
| `train_candidate.py`, `configs/candidate-lr.yaml`, `configs/candidate-lr-2008-2023.yaml` | Task 5, A11 | Train one candidate bundle on its configured window (`training_seasons`: 2008–2022 for the champion's configuration, 2008–2023 for the between-season retrain) into the gitignored `ml/outputs/candidates/` (`--compare-with <bundle>` checks reproducibility) |
| `quality_gate.py` | Task 5, A11 | The quality gate: candidate vs champion on a registered frozen set (`--eval-set`, default `validation-v1`); `--check-champion` is the Jenkins stage |
| `promote.py` | Task 5 | Gate a candidate and, only if it passes, add it to `models/` and replace `models/champion.json` atomically |
| `adaptive_experiment.py`, `adaptive_report.py`, `configs/m8-adaptive.yaml` | M8.2.1 | Research-only chronological adaptation experiment on 2026, pre-registered; run once (`--reproduce`, `--write-report` as above) |

## Regenerating the datasets

From the repository root, in the Python 3.12 environment described in `ipl_core/README.md`:

```bash
python ml/download_data.py              # fetch data/raw/ipl_json-20261202.zip and verify it against data/manifest.yaml
python ml/build_datasets.py             # build data/processed/states-v2/, validate it, rewrite ml/reports/dataset-report.md
python ml/build_datasets.py --verify    # rebuild in a temporary directory; every file must be byte-identical
python ml/validate_datasets.py          # re-run the validation checks on the existing build
```

The build takes a few seconds. It exits non-zero if any validation check fails. The same snapshot and code
always produce byte-identical files (no timestamps; floats written with Python's shortest round-trip `repr`).

## Dataset layout (`data/processed/states-v<FEATURE_VERSION>/`, gitignored)

| File | Contents |
|---|---|
| `train.csv`, `validation.csv`, `test.csv`, `holdout.csv` | Training/evaluation rows: every **non-terminal** chase state, state 0 included, chronological by match date |
| `terminal.csv` | The terminal state of every usable match (outcome `chase_won` / `chase_lost`), for replay and audit |
| `matches.csv` | Every match in the snapshot: split, status (`usable`, `excluded`, `undecided`), all exclusion reasons, counts, warnings |
| `manifest.json` | Source checksums, feature version and columns, split boundaries, per-split counts, file row counts and SHA-256 |
| `validation.json` | Result of every validation check |

Split by season, whole matches only: train 2008–2022, validation 2023, test 2024–2025, extra hold-out 2026.
The 2026 split keeps the name `holdout` in files and code, but since M8.2 it has been evaluated once and is
the simulated-live demonstration set (see below).

State columns: `match_id`, `date`, `split`, `state_index`, `delivery_seq` and `actual_delivery` trace each row
to its source delivery. `target`, `runs`, `legal_balls_bowled`, `wickets_fallen`, `declared_unavailable` and
`effective_wickets_lost` are audit metadata. Then come the nine model features (`ipl_core.FEATURE_COLUMNS`),
then `is_terminal`, `outcome` and `label`. Models take **only** `FEATURE_COLUMNS` as input. `target` is not a
feature.

Matches that are excluded (any contract exclusion reason, including `outcome_disagreement`) and chases that
end undecided produce no rows. They are listed in `matches.csv` and counted in the manifest and the report.

## Training and evaluation (M4)

```bash
uv pip install -e "./ipl_core[dev,ml]" --config-settings editable_mode=compat
python ml/train_models.py               # ~30 s: search, select on validation, freeze, ml/reports/m4-model-report.md
python ml/evaluate_test.py              # ONCE: test 2024–2025 of the frozen model, ml/reports/m4-test-report.md
python ml/evaluate_test.py --reproduce  # confirm the recorded test results are reproduced exactly
```

- Every model is fitted on the training split (2008–2022) only. Configurations are chosen by validation
  (2023) match-weighted log-loss (`ipl_core.metrics`, the contract's definitions).
- `ml/outputs/m4/` (gitignored) holds the models (`models/*.joblib`, scikit-learn Pipelines in the contract's
  bundle form), `search_results.csv`, predictions, `selection.json` (frozen configuration, seed, config, data
  and model checksums, library versions), `validation_results.json`, `test_results.json` and `train.log`.
- Test discipline: `evaluate_test.py` checks that the config, model and data match `selection.json`, refuses
  a second evaluation, and `train_models.py` refuses to run for an experiment whose test set was evaluated.
  A new experiment needs a new config with a new `experiment` name and `output_dir`.
- The 2026 hold-out (`holdout.csv`) cannot be loaded by the M4 code.

## One-time 2026 evaluation (M8.2)

```bash
python ml/evaluate_holdout.py                  # ONCE: the champion on the 70 usable 2026 matches
python ml/evaluate_holdout.py --reproduce      # recompute everything; must equal the record; writes nothing
python ml/evaluate_holdout.py --write-report   # re-render the report and figure from the record (no data read)
```

The champion `20261205-lr-3c091d5c8cc8` was evaluated on 2026 once, on 2026-12-07, before any 2026 match is
used in the simulated-live demo. Results: `ml/reports/m8-holdout-report.md`. The proposed contract change is
`ml/reports/contracts-rev8-text.md`.

- **Inputs are verified before any prediction:**
  - the snapshot archive and its contents against `data/manifest.yaml`;
  - the extracted 2026 files against the archive;
  - the M3 build against the manifest recorded in the bundle;
  - eligibility: `ipl_core` and the M3 build must both give 74 matches, 70 usable, and the four agreed
    exclusions, or the script stops;
  - every 2026 state, recomputed with `ipl_core.states`;
  - the champion, which must be the exact file M4 evaluated on test.
- **Same methodology as M4.** It uses `configs/m4.yaml` (read only), `ipl_core.metrics`, the training base
  rate and the match-level bootstrap. Predictions go through `ipl_core.model.Bundle.predict_proba`, the
  backend's path.
- **Run once.** The record `ml/reports/m8-holdout-results.json` is tracked, so even a fresh clone refuses a
  second evaluation. Nothing is trained, tuned or selected, and the bundle is not changed. `modeling.load_split`
  still refuses the hold-out; only this script and the M8.2.1 experiment read it, through
  `modeling._read_split`.
- **Not independent evidence afterwards.** From now on 2026 is the simulated-live demonstration set. Do not
  use it to choose or tune any model.
- **Outputs:**
  - `ml/reports/m8-holdout-results.json` (the record);
  - `ml/reports/m8-holdout-report.md` and `ml/reports/figures/m8/holdout-calibration.png`;
  - the state-level predictions in the gitignored `ml/outputs/m8-holdout/`.

## Chronological adaptation experiment (M8.2.1, research only)

```bash
python ml/adaptive_experiment.py                  # ONCE: train, shadow, gate and score the candidates
python ml/adaptive_experiment.py --reproduce      # rerun in memory; must equal the record; writes nothing
python ml/adaptive_experiment.py --write-report   # re-render the report and figures from the record
```

Does retraining on completed 2026 matches improve predictions on later 2026 matches? Results:
`ml/reports/m8-adaptive-report.md`. The proposed contract change is `ml/reports/contracts-rev9-text.md`.

- **Pre-registered.** `configs/m8-adaptive.yaml` (five date blocks W0–W4, candidate training data, promotion
  thresholds) was frozen before any candidate was trained. The record stores its SHA-256, and `--reproduce`
  refuses to compare against a changed config. The tracked record `ml/reports/m8-adaptive-results.json` makes a
  second run refuse. A different design needs a new experiment name, config and output directory.
- **Strategies on the same W1–W4 matches:** A, the frozen champion; B, gated: candidate C_k shadows block k
  and serves from block k+1 only after passing the gate (W4's gate is report-only); C, always retrain: C_k
  serves block k.
- **Candidates** C1–C4 use the champion's exact configuration, fitted on the train split (≤ 2022) plus every
  usable 2026 match dated before their block. A fit with no 2026 data reproduces the champion exactly.
- **Research only.** Candidates, state-level predictions and the event log go to the gitignored
  `ml/outputs/m8-adaptive/`, never to `models/`. No candidate becomes the champion.
- **Outputs:** the record; the report and `ml/reports/figures/m8-adaptive/` (four reliability diagrams).

## Quality gate and model promotion (Task 5)

```bash
python ml/freeze_eval_set.py --verify                         # the frozen set is reproduced from the snapshot
python ml/train_candidate.py                                  # stage ml/outputs/candidates/<version>/
python ml/train_candidate.py --compare-with models/20261205-lr-3c091d5c8cc8   # ... and check it reproduces a bundle
python ml/promote.py ml/outputs/candidates/<version> --dry-run                # gate report only
python ml/promote.py ml/outputs/candidates/<version>                          # promote on a pass
python ml/quality_gate.py --check-champion                    # what Jenkins runs before building images
```

**1. Frozen evaluation set.** `data/eval/validation-v1/` holds the 74 original Cricsheet files of the 2023
season (71 usable, 8,428 states), `manifest.json` (per-file SHA-256, set checksum, counts) and `README.md`.
`quality_gate.py` pins the set checksum, verifies every file and the counts, and builds the states with the
installed `ipl_core`; they equal the M3 `validation.csv` rows. It is a regression set (the matches used to
select M4), **not independent evaluation evidence**.

**2. Candidate.** `train_candidate.py` fits one fixed configuration (`configs/candidate-lr.yaml` is the
champion's M4 configuration; a different file defines a different candidate) on the **train split only**:
`modeling.load_split` verifies checksums and refuses the 2026 hold-out, every season must be in 2008–2022,
and no frozen-set match may be among the training rows. It fits twice and reloads the saved file: predictions
must be identical (byte-identical files are not required). The bundle (metadata with configuration, data
provenance, base rate, library versions, commit and whether the code had uncommitted changes) is staged in a
temporary directory, checked with `load_bundle()` and renamed. Nothing under `models/` is touched.

**3. Gate** (`docs/contracts.md` section 7):
- Leakage: a bundle trained on 2023 or later is refused (exit 2).
- Compare mode: paired match-level bootstrap of candidate − champion, 2000 resamples, seed 20261205, 95%
  interval; margins 0.005 (match-weighted log-loss) and 0.002 (match-weighted Brier). Per metric:
  non-inferior if the upper bound ≤ margin, regression if the lower bound > 0, otherwise inconclusive.
- **Non-inferior on both → passed. A regression on either → failed. Otherwise inconclusive: passed only if
  each inconclusive metric's mean difference ≤ its margin, and then promoted only with explicit human
  approval (`--accept-inconclusive`).**
- Identical predictions to the champion → failed (no change).
- First-model mode (no champion): at least 10% better than the base rate in both metrics.
- Accuracy, state-weighted metrics and ECE are reported, never decisive.

Exit codes: 0 passed, 1 failed, 2 error, 3 passed but inconclusive (needs approval).

**4. Promotion.** `promote.py` refuses a candidate trained from uncommitted code (`--dry-run` still gates it).
On a pass it copies the bundle with `gate-report.json` into `models/<version>/` (temporary directory, then
rename) and replaces `champion.json` atomically after validating it, with `previous`, the gate mode and
outcome, human approval, the set checksum and the report's SHA-256. On rejection or any error, `models/`
is unchanged; if the pointer write fails, the new bundle directory is removed again.

**Between-season retraining (amendment A11).** See the section below.

**5. Deployment.** Review, commit and push the new bundle and `champion.json`. Jenkins re-runs the gate
(`--check-champion`) before building images; the runtime image contains `models/` and the backend loads the
champion at startup, so the rolling update, smoke tests and automatic rollback apply unchanged. Jenkins
passes the version in `champion.json` to the smoke test, which requires `/version` to report it. Rollback:
revert the promotion commit (or let Ansible roll back to the previous image, which holds the previous
champion).

Retraining the champion's configuration reproduces the champion (identical predictions; here also an
identical file), so the gate reports "no change" and nothing is promoted. A genuinely new candidate needs a
different configuration or new training data.

## Between-season retraining (amendment A11)

The champion was trained on 2008–2022. The between-season retrain adds the completed 2023 season and compares
the candidate with the champion on the 2024 and 2025 seasons, which neither model was trained on
(`docs/contracts.md` section 7, "Amendment A11").

```bash
python ml/freeze_eval_set.py --name validation-v2 --verify                    # 2024-2025 set, byte for byte
python ml/train_candidate.py --config ml/configs/candidate-lr-2008-2023.yaml  # stage the 2008-2023 candidate
python ml/promote.py ml/outputs/candidates/<version> --eval-set validation-v2 --dry-run   # gate report only
python ml/promote.py ml/outputs/candidates/<version> --eval-set validation-v2            # promote on a pass
```

- **Data.** `configs/candidate-lr-2008-2023.yaml` is the champion's configuration with one change, the
  window `training_seasons: [2008, 2023]` (training split plus the 2023 validation split; 977 matches,
  113,865 states). Nothing was tuned. Test seasons (2024–2025) and the 2026 hold-out can never be in a
  window; the window must end before the first season of the configured frozen set, and no frozen-set match
  may be a training row.
- **Frozen set `validation-v2`.** The 145 original Cricsheet files of 2024 and 2025: 138 usable matches and
  15,941 states (identical to the M3 test rows), checksum
  `sha256:b3438a548c5db9bbb53749403e232935e7c74cf9eec23413c60fe8765f035a0b`, pinned in `quality_gate.py`.
  The gate reproduces the champion's recorded 2024–2025 test metrics on it exactly.
- **Gate.** The unchanged M5-5 rule (same margins, bootstrap, decisions and human-approval rule). The leakage
  guard uses the set's first season: a 2008–2023 candidate is refused on `validation-v1` and accepted on
  `validation-v2`. `--check-champion` uses the set recorded in `champion.json`, so the Jenkins command is the
  same before and after such a promotion.
- **Limitations (state them with any `validation-v2` result).** 2024–2025 were the champion's one-time M4
  test seasons, reported before this set existed, so gate results on it are operational comparisons, not
  independent evaluation evidence. A candidate selected with it has no untouched test season left (2026 was
  used by M8.2 and M8.2.1). A candidate trained on 2023 replays 2023 matches in-sample.
- **In Jenkins.** The manually triggered job `ipl-ml-retrain` (`ci/retrain.Jenkinsfile`, `docs/jenkins.md`)
  runs the first three commands above, after rebuilding the processed dataset, and archives the candidate
  and the gate report. It never runs the fourth, so promoting a candidate stays a human step: run
  `ml/promote.py` without `--dry-run` (with `--accept-inconclusive` only for an approved inconclusive pass),
  then open a reviewed pull request.
