# models/

Versioned model bundles served by the application. They are loaded with `ipl_core.model` (see
`ipl_core/README.md`).

```
models/
  champion.json                    # {"version": "<bundle>", "previous": ..., "gate": {...}, ...}
  20261205-lr-3c091d5c8cc8/
    model.joblib                   # scikit-learn Pipeline over the nine ipl_core.FEATURE_COLUMNS
    metadata.json                  # see below
```

**Current champion: `20261205-lr-3c091d5c8cc8`.** It is the M4 Logistic Regression, trained on 2008–2022
matches (906 matches, 105,437 states) and selected on 2023 validation. `model.joblib` is a byte copy of
`ml/outputs/m4/models/logistic_regression.joblib`:
`sha256:3c091d5c8cc8a1011044a0815f3f0f4ca5e4d193a59c340567165cf15b59576a`.

Bundle names follow `<training date>-<lr|xgb>-<first 12 hex digits of the model SHA-256>`.

`metadata.json` records:
- `bundle_format` (1), `version`, `algorithm`, `model_sha256`;
- `feature_version` (2) and the ordered `feature_columns`;
- `training`: seasons, counts, configuration and seed;
- `base_rate`: chasing-team win rate over the training matches;
- `libraries.required`: exact versions enforced at load time (numpy, pandas, scikit-learn, joblib).
  `libraries.training_environment` is for information only;
- `historical_m4_results`: the 2023 validation and the one-time 2024–2025 test results recorded in M4
  for this exact file. They are copied unchanged and never recomputed.

The one-time 2026 evaluation of `20261205-lr-3c091d5c8cc8` (M8.2) is not in its metadata, because bundles are
never edited. It is recorded in `ml/reports/m8-holdout-results.json` and `ml/reports/m8-holdout-report.md`.

Rules:
- Bundles are never edited or overwritten. A new model gets a new directory: `ml/package_bundle.py`
  refuses an existing version.
- `champion.json` is replaced atomically; `previous` names the bundle it replaced. The current pointer
  was set by `python ml/package_bundle.py --set-champion` before the quality gate existed, so Jenkins checks
  it with the gate's first-model rule.
- **New champions are promoted only by `python ml/promote.py`** after passing the quality gate
  (`ml/README.md`, "Quality gate and model promotion"). A promoted bundle also holds its `gate-report.json`,
  and `champion.json` then records the gate: mode, result, outcome, human approval, evaluation-set
  checksum and the report's SHA-256. Earlier bundles are never deleted, so `previous` stays loadable.
- Joblib files are pickles. Load bundles only from this repository.
