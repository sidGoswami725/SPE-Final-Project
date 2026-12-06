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
