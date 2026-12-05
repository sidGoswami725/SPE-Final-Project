# M5 design proposal: packaging, reproducibility and the quality gate

**Status: approved in principle (2026-12-05). Nothing is implemented yet; `docs/contracts.md` is
unchanged.** The amendments in Part C become revision 7, applied only after revision 6 is merged.

Decisions (2026-12-05):

| # | Decision |
|---|---|
| 1 | Ship the exact M4 artifact (2008–2022). No retraining. Packaging requires byte-identical reproduction from the committed M0–M4 code; if it differs, stop and investigate |
| 2 | Gate option 1. A clear regression on either metric fails. An inconclusive result may pass only if both point estimates are within their margins and neither metric is a clear regression. Each metric's classification is shown, inconclusive results need explicit human approval, and nothing is described as independent validation |
| 3 | Revision 6 is merged first; then M5-1 to M5-5 are reviewed and applied as revision 7 |
| 4 | Runtime pins (numpy 2.5.5, pandas 3.1.2, scikit-learn 1.9.1, joblib 1.6.0) are provisional until the complete dependency graph is validated on Python 3.12, the M1 Mac and the Linux AMD64 backend image (section D) |
| 5 | The packaged M4 artifact replaces the stub bundle. The bundle contract and prediction interface are published early for backend integration |

The evidence quoted below comes from M4 (`m4-model-report.md`, `m4-test-report.md`). The additional
measurements in A.3 use only the train and validation splits. Test was not rerun, and the 2026 hold-out
was not read.

---

## Part A. Decisions to review

### A.1 Production training data: recommendation **do not retrain on 2008–2023 in M5**

**Recommendation: the first production candidate is the exact M4 artifact, trained on 2008–2022.** It is
packaged unchanged as a bundle.

| | A. Ship the M4 artifact (recommended) | B. Retrain on 2008–2023 with the frozen M4 configuration |
|---|---|---|
| Independent evidence | Yes. The 2024–2025 test result applies to this exact file (`sha256:3c091d5c…`) | None. No untouched season is left to test it on: 2024–2025 must not be reused, and 2026 stays untouched |
| Quality gate on the 2023 set | Valid as a regression check. 2023 was used for selection but not for fitting | **In-sample.** The candidate was fitted on the gate's own matches, so its gate score is optimistic |
| First-model base-rate gate | Meaningful | Inflated, both by the in-sample score and by a base rate computed with 2023 included |
| Benefit | – | 71 more matches (+7.8% of training matches) |

In M4, the model's own training split scored match-weighted log-loss 0.410 against 0.480 on validation.
Scoring a model on matches it was fitted on is optimistic by roughly that kind of margin. With B, the gate
would therefore no longer protect anything, and no independent check would remain.

**Revisit B when a new frozen set exists.** For example, after the final report the 2026 season could
become `validation-v2`, and a model trained through 2023 or later could then be gated properly.

If you nevertheless choose **B**, the following is required:
- its metadata must state `training.seasons = [2008, 2023]`, `evidence.independent_test = null`, and
  `evidence.basis = "configuration selected and tested as M4 artifact <sha>; this artifact itself was not
  evaluated on 2024–2025"`;
- its `metrics.test` stays empty;
- the gate report must be marked `in_sample: true`.

I would not promote B through the automatic gate.

**Preserving the original M4 artifact, in both options:**
- `ml/outputs/m4/` is never written again. `train_models.py` already refuses to run for experiment `m4`,
  because its test set has been evaluated.
- Packaging copies the bytes of `ml/outputs/m4/models/logistic_regression.joblib` and verifies the SHA-256
  recorded in `selection.json`. It never refits.
- **Before packaging, the model is reproduced from the commit that holds the M4 code.** The bundle's
  `training_commit` must name real code. I rerun the M4 training into a temporary directory from that
  commit and require a byte-identical model; M4 runs were deterministic, with identical model checksums
  across runs.
  - **Prerequisite: you commit the M0–M4 code first.** Today the work is uncommitted.
- Option B, if chosen, is a new experiment with its own output directory and bundle version. It never
  replaces the M4 bundle.

### A.2 Frozen promotion evaluation set `data/eval/validation-v1/`

`ml/freeze_eval_set.py` (run once) reads the checksum-verified snapshot archive. It selects every match
whose season is 2023: **74 files, 6.5 MB**, of which 71 are usable, 2 D/L and 1 no result. It copies
their **original bytes unchanged** to `data/eval/validation-v1/<match_id>.json` and writes:

- **`manifest.json`:**
  - `eval_set: "validation-v1"`, `seasons: [2023]`, and a `purpose` field (wording below);
  - the source archive and contents checksums;
  - per-file SHA-256, and a set checksum: SHA-256 over sorted lines `"<file> <sha256>\n"`;
  - `matches: 74`, `usable: 71`, and exclusion counts by primary reason, as computed by the `ipl_core`
    used to create the set.
- **`README.md`:** the purpose statement and the Cricsheet ODC-BY attribution.
- The script refuses to write if the directory exists. The set is immutable, and a new set gets a new name.

Purpose wording, in the manifest, the README and every gate report:

> Development-validation / regression set. These are the same 2023 matches used to select the M4 model.
> Gate results on this set compare a candidate with the champion operationally; they are **not
> independent evaluation evidence**. Independent evidence for a bundle is its recorded 2024–2025 test
> result, where one exists.

How the gate uses the set:
- It verifies the set checksum.
- It parses every file with the **installed `ipl_core`** and applies the exclusion rules.
- It builds the non-terminal states with `match_states` and scores them with `ipl_core.metrics`.
- If the usable-match count or the exclusion counts differ from the manifest, the gate **fails as an
  error**. That would mean the installed `ipl_core` changed its rules, which needs a contract change,
  not a silent re-basing.

Tests will show that:
- the gate's states for this set equal the M3 `validation.csv` rows exactly;
- the gate's metrics for the M4 model reproduce M4's validation figures exactly (MW log-loss 0.4803,
  MW Brier 0.1606).

### A.3 Quality-gate methodology

**The current rule** (compare mode) passes a candidate whose point-estimate match-weighted log-loss is
at most the champion's + 0.005, and its Brier at most + 0.002.

**Review.** A point estimate on 71 matches carries far more noise than these tolerances. Paired
match-level bootstrap, 2000 resamples, 95% intervals of candidate − champion on the 2023 set:

| Candidate vs the selected LR (C = 0.001) | Log-loss 95% interval | Brier 95% interval |
|---|---|---|
| Same configuration, match-balanced weights (near-identical model) | [−0.0032, +0.0032] | [−0.0013, +0.0011] |
| C = 0.003 (neighbouring configuration) | [−0.0166, +0.0363] | [−0.0048, +0.0120] |
| C = 0.01 | [−0.0344, +0.0901] | [−0.0106, +0.0253] |
| XGBoost (statistical tie in M4) | [−0.0515, +0.0543] | [−0.0210, +0.0216] |

Only near-identical models can be shown to be within ±0.005. For anything materially different, the
point-estimate rule passes or fails largely by chance.

**Proposal: a paired match-level bootstrap per primary metric (MW log-loss, MW Brier).**
- d = candidate − champion, per usable match.
- 2000 resamples of matches, fixed seed recorded in the report, so a gate run is deterministic.
- 95% percentile interval [lo, hi].
- The margin δ keeps the existing provisional values: **0.005 for log-loss and 0.002 for Brier. No new
  thresholds.**

| Outcome per metric | Condition | Meaning |
|---|---|---|
| **Non-inferior** | hi ≤ δ | Confidently not worse than the champion by more than δ |
| **Clear regression** | otherwise, if lo > 0 | Confidently worse than the champion |
| **Inconclusive** | otherwise | The set cannot tell |

**Decision.** A clear regression on either metric fails. Non-inferior on both passes. For inconclusive,
you need to choose:

- **Option 1, recommended (approved 2026-12-05):** an inconclusive result **passes only if both point estimates are ≤ δ.**
  That is today's rule, with the new regression veto added. The report and the PR status label it
  `inconclusive`, so the required human approver sees that the evidence is weak.
  - This is strictly safer than the current rule: it newly blocks candidates that are confidently worse,
    even when their point estimate is within δ.
  - It doesn't freeze development.
- **Option 2, strict:** an inconclusive result fails.
  - This is statistically conservative.
  - By the table above, almost every real model change would be blocked. Only retrains of the same
    configuration could ever pass. A different model would need the reset route or a larger frozen set.

**Unchanged:** state-weighted metrics are reported and never decide. The load check comes first, as
today. **First-model and reset modes keep the base-rate rule exactly:** at least 10% better than the
base rate in both MW log-loss and MW Brier, on point estimates. The bootstrap interval against the base
rate is added to the report for information only.

One clarification is required. In CI the gate has no training data, so **the base rate p is read from
the candidate bundle's metadata.** It is computed at training time from that bundle's training matches,
one count per match, as section 7 already defines.

---

## Part B. Implementation plan (after approval)

| # | Component | Design |
|---|---|---|
| 1 | Bundle | `models/<YYYYMMDD>-lr-<sha12>/`: `model.joblib` (the M4 bytes) and `metadata.json` (Part C, M5-3). It carries `model_sha256`, the training block, base rate, evidence, validation and test metrics (copied from the one-time M4 records, never recomputed) and library versions. Created by `ml/package_bundle.py`: reproduce, then copy into a temporary directory, then atomic rename. Refuses to overwrite an existing bundle |
| 2 | `ipl_core.model` | `load_bundle(path) -> Bundle`; `Bundle.predict_proba(rows) -> list[float]` (P(chasing team wins)). Rows are mappings with exactly `FEATURE_COLUMNS`; terminal rows are refused. `version`, `algorithm`, `metadata` are attributes. Heavy imports are lazy, so `import ipl_core` stays dependency-free |
| 3 | Compatibility checks | **In this order, before unpickling:** metadata parses and has the schema; `bundle_format == 1`; `feature_version == FEATURE_VERSION` and `feature_columns == FEATURE_COLUMNS`; every library in `libraries.required` installed at the exact version (missing `xgboost` gets its own message); `model_sha256` matches. **Then** `joblib.load`. **After loading:** the object is a scikit-learn `Pipeline` with `feature_names_in_ == FEATURE_COLUMNS`, and a smoke prediction on a fixed state 0 is finite and inside (0, 1). Each failure is a typed `BundleError` subclass |
| 4 | Evaluation | `ipl_core.gate`: frozen-set loading and verification (A.2), states via `match_states`, metrics via `ipl_core.metrics` (unchanged, shared with M4) |
| 5 | Comparison | `python -m ipl_core.gate --eval-set data/eval/validation-v1 --candidate models/<v> [--champion models/<v>] [--reset]`. It writes a JSON report and prints a summary. Exit codes: 0 pass, 1 fail (regression, inconclusive under option 2, below base rate), 2 error (invalid set, unloadable candidate, missing files). It needs only `ipl_core[model]` |
| 6 | Registry | `models/champion.json` (Part C, M5-5) is written only by `ml/promote.py <version>`. It runs the same gate locally against the current champion; **only on a pass** does it write a temporary file, validate it (bundle exists, `load_bundle` accepts it) and `os.replace` it. `previous` is set to the old champion |
| 7 | Safe rejection | On any failure, `champion.json` and every bundle stay untouched and the exit code is non-zero. The previous champion keeps serving: the backend reads `champion.json` only at startup. Jenkins wiring (DevOps-owned) only needs to call the command in item 5 with the base branch's champion |
| 8 | Tests | Listed below |
| 9 | Dependency split | `ipl_core` core: no dependencies. `[model]`: `numpy`, `pandas`, `scikit-learn`, `joblib`, pinned to the bundle's versions. `[xgboost]`: `xgboost` only. `[ml]`: `[model]` + `xgboost`, `pyyaml`, `matplotlib` (training). The backend image and the gate install `ipl_core/requirements-model.lock` (the complete transitive graph, section D) plus `[model]` only |

**Tests (item 8):**
- **Bundles:**
  - corrupted model bytes give a checksum error, and nothing is unpickled;
  - truncated, invalid or missing `metadata.json`; missing `model.joblib`; a missing bundle directory;
  - feature version 1, reordered `feature_columns`, a wrong `bundle_format`;
  - a library version mismatch, and an XGBoost bundle without `xgboost` installed;
  - a non-Pipeline object, and a Pipeline whose feature names differ.
- **Prediction:**
  - wrong keys, terminal rows, non-numeric values;
  - `Bundle.predict_proba` from `MatchState.features()` equals the M4 validation predictions exactly.
- **Frozen set:**
  - a tampered file or manifest gives a set-checksum error;
  - a missing file;
  - exclusion counts that differ from the manifest;
  - its states equal `validation.csv`;
  - the gate reproduces M4's validation metrics.
- **Gate:**
  - synthetic per-match differences produce each outcome (non-inferior, clear regression, inconclusive),
    with a deterministic seed;
  - the first-model pass and fail at 10%;
  - reset mode without a reason is refused;
  - an unloadable champion in compare mode is an error, not a pass.
- **Promotion:**
  - a failed gate leaves `champion.json` byte-identical;
  - a failure while writing the temporary file leaves the old file intact;
  - an invalid candidate is never written;
  - `previous` is set correctly.
- **Dependency isolation:**
  - an LR bundle loads and predicts with `xgboost` import blocked;
  - an LR bundle's `libraries.required` excludes `xgboost`.
- **Preservation:**
  - packaging refuses an existing bundle;
  - packaging verifies the M4 checksum and never writes to `ml/outputs/m4/`.

**Order:**
1. You commit M0–M4.
2. Approve this proposal, and merge revisions 6 and 7 into the contract.
3. I implement items 2–9 with tests.
4. Freeze `validation-v1`.
5. Reproduce and package the M4 bundle.
6. A local first-model gate run (expected to pass: 32.2% and 37.6% against the 10% required).
7. You open the promotion PR.

---

## Part C. Exact contract amendments (revision 7, on top of revision 6)

### M5-1. Section 0: replace the bullet "These libraries must have **identical versions** …" with

- Each model bundle records the exact versions of the libraries needed to load and run it, in
  `libraries.required`:
  - a Logistic Regression bundle requires `numpy`, `pandas`, `scikit-learn`, `joblib` and `scipy`
    (used by scikit-learn's one-hot encoding);
  - an XGBoost bundle additionally requires `xgboost`.

  The runtime must have exactly these versions, and `load_bundle()` enforces this (section 2). The
  Python patch version and the other transitive packages are recorded in `libraries.recorded` for
  information.
- Dependency groups in `ipl_core/pyproject.toml`:
  - the core package (parsing, states, features, metrics) has **no** dependencies;
  - `ipl_core[model]` adds the bundle runtime (`numpy`, `pandas`, `scikit-learn`, `joblib`), pinned to
    the versions recorded by the current champion;
  - `ipl_core[xgboost]` adds `xgboost`, needed only to load XGBoost bundles;
  - `ipl_core[ml]` adds the training tooling (`xgboost`, `pyyaml`, `matplotlib`).
- **`ipl_core/requirements-model.lock`** pins the **complete** runtime graph, transitive packages
  included, generated with `uv pip compile` for Python 3.12. For the M4 bundle:
  - `numpy==2.5.5`, `pandas==3.1.2`, `scikit-learn==1.9.1`, `joblib==1.6.0`, `scipy==1.18.1`;
  - `threadpoolctl==3.8.0`, `narwhals==2.30.0`, `python-dateutil==4.0.0`, `tzdata==2026.6`,
    `cloudpickle==3.1.3`.

  The backend image and the quality gate install this lock plus `ipl_core[model]`. They never install
  `xgboost` while the champion is a Logistic Regression bundle. Training environments use the same
  versions for these packages.

### M5-2. Section 1, Public API: after the code example, add

- `load_bundle(path) -> Bundle` raises a `BundleError` subclass when a bundle cannot be used:
  - `BundleNotFound`;
  - `BundleCorrupt`: unreadable metadata, or a checksum mismatch;
  - `IncompatibleBundle`: bundle format, feature version or feature columns;
  - `IncompatibleLibraries`: a missing or different library version.

  The checks run before the model file is unpickled.
- `Bundle.predict_proba(rows) -> list[float]` takes mappings with exactly the `FEATURE_COLUMNS` keys, for
  example `MatchState.features()`. It returns P(chasing team wins) for each row. It raises `ValueError`
  for wrong keys or for a terminal state (`runs_remaining <= 0`, `balls_remaining <= 0` or
  `wickets_remaining <= 0`). `Bundle` exposes `version`, `algorithm` and `metadata`.
- `ipl_core.model` needs `ipl_core[model]`. The rest of `ipl_core` needs no third-party package.

### M5-3. Section 2: replace the `metadata.json` example and the paragraph after it with

```json
{
  "bundle_format": 1,
  "version": "<YYYYMMDD>-<lr | xgb>-<sha12>",
  "algorithm": "<logistic_regression | xgboost>",
  "feature_version": 2,
  "feature_columns": ["runs_remaining", "balls_remaining", "..."],
  "model_sha256": "sha256:<hex of model.joblib>",
  "trained_at": "<ISO-8601 UTC timestamp>",
  "training_commit": "<40-char git SHA of the code that reproduces model.joblib byte for byte>",
  "training": {"seasons": [2008, 2022], "matches": "<int>", "states": "<int>", "weighting": "<state | match_balanced>",
               "params": {"<hyper-parameter>": "<value>"}, "seed": "<int>", "experiment": "<name>"},
  "base_rate": {"p": "<float>", "chase_wins": "<int>", "training_matches": "<int>"},
  "dataset": {"source": "cricsheet ipl_json", "checksum": "sha256:<hex>", "manifest_version": 1},
  "split": {"train_until": 2022, "validation": [2023], "test": [2024, 2025]},
  "evidence": {
    "selection": "validation 2023, match-weighted log-loss",
    "independent_test": {"seasons": [2024, 2025], "evaluated_artifact_sha256": "sha256:<hex>"}
  },
  "metrics": {
    "validation": {"state_weighted": {"...": "..."}, "match_weighted": {"...": "..."}, "n_matches": "<int>", "n_states": "<int>"},
    "test": "<same shape; copied from the one-time test record of this exact artifact, else null>"
  },
  "calibration": {"validation": [{"bin": "<0.0-0.1>", "count": "<int>", "mean_predicted": "<float>", "observed": "<float>"}]},
  "libraries": {"required": {"numpy": "<x.y.z>", "pandas": "<x.y.z>", "scikit-learn": "<x.y.z>", "joblib": "<x.y.z>",
                             "scipy": "<x.y.z>"},
                "recorded": {"python": "3.12.<patch>", "threadpoolctl": "<x.y.z>", "narwhals": "<x.y.z>",
                             "python-dateutil": "<x.y.z>", "tzdata": "<x.y.z>", "cloudpickle": "<x.y.z>"}}
}
```

- `evidence.independent_test` is `null`, and `metrics.test` is `null`, unless this exact file
  (`evaluated_artifact_sha256 == model_sha256`) was evaluated once on the test seasons. Test metrics are
  copied from that record and never recomputed for a bundle.
- `load_bundle()` **refuses**, with a clear error, a bundle in any of these cases:
  - `bundle_format` is not 1;
  - its `feature_version` or `feature_columns` differ from `ipl_core`;
  - `model.joblib` does not match `model_sha256`;
  - a library in `libraries.required` is missing or has a different version.

  These checks run before unpickling. After loading, the model must be a scikit-learn `Pipeline` with
  `feature_names_in_` equal to `FEATURE_COLUMNS`.
- Loading an XGBoost bundle requires the optional `ipl_core[xgboost]` dependency.

Replace the **Stub bundle** paragraph with:

> **First bundle:** the M4 Logistic Regression artifact is packaged unchanged (reproduced byte for byte
> from `training_commit`) and serves backend integration. No separate stub bundle is needed.

### M5-4. Section 7, Frozen evaluation set: replace the first bullet with

- `data/eval/validation-v1/` holds the **74 original Cricsheet JSON files of the 2023 season**, copied
  byte for byte from the recorded snapshot. Alongside them are `manifest.json` (source checksums,
  per-file SHA-256, the set checksum, `matches`, `usable` and exclusion counts by primary reason) and a
  `README.md` with the attribution.
  - **Purpose: a development-validation / regression set.** These are the matches used for model
    selection, so gate results on it are operational comparisons, **not independent evaluation
    evidence**.
  - The gate verifies the set checksum. It computes states with the installed `ipl_core` (so the set
    does not depend on a feature version) and fails with an error if the usable-match or exclusion
    counts differ from the manifest.
  - The set is never modified; a new set gets a new directory name.

### M5-5. Section 7, Gate rules: replace the compare-mode rule with (option 1, approved)

**Compare mode (a champion exists on the base branch and loads):**
- **Bootstrap:** for each primary metric (match-weighted log-loss, match-weighted Brier), the gate takes
  the per-match difference d = candidate − champion over the usable matches of the frozen set. It
  computes the mean and a 95% percentile interval [lo, hi] from 2000 paired resamples of matches, with a
  fixed seed recorded in the report.
- **Margins:** δ = 0.005 for log-loss and δ = 0.002 for Brier. These are provisional and may be tuned
  once real comparisons exist.
- **Classification per metric:**
  - **non-inferior** if hi ≤ δ;
  - otherwise **clear regression** if lo > 0;
  - otherwise **inconclusive**.
- **Result.** The candidate passes only if all of these hold:
  - `load_bundle()` accepts it;
  - neither metric is a clear regression;
  - each metric is either non-inferior, or inconclusive with a mean difference ≤ δ.

  A clear regression on either metric always fails.
- **Report:** the gate report records each metric's classification separately, with its mean
  difference, interval and margin. It also records the seed and the frozen-set purpose statement. It
  never describes the result as independent validation.
- **Labels:** the PR status reads `passed (non-inferior)`, `passed (inconclusive)`,
  `failed (regression)` or `failed (inconclusive)`.
- **Inconclusive results need human approval.** A `passed (inconclusive)` result is never merged on the
  gate alone. The promotion PR's approver must explicitly acknowledge in the review the inconclusive
  metric or metrics shown in the gate report. That PR also records `"outcome": "inconclusive"` in
  `champion.json`.

In **first-model** and **reset** mode, p is the candidate bundle's recorded `base_rate.p`, from its
training matches. The 10% rule is unchanged. The bootstrap interval against the base rate is reported
for information.

In `models/champion.json`, `gate` gains `"outcome": "<non_inferior | inconclusive | first_model | reset>"`
and `"report_sha256": "sha256:<hex>"`.

---

## Part D. Runtime dependency validation (decision 4)

The full graph for the four direct pins was resolved with `uv pip compile` for Python 3.12, wheels
only, for each target. It is **identical on every target, 10 packages and no `xgboost`**:

> cloudpickle 3.1.3, joblib 1.6.0, narwhals 2.30.0, numpy 2.5.5, pandas 3.1.2, python-dateutil 4.0.0,
> scikit-learn 1.9.1, scipy 1.18.1, threadpoolctl 3.8.0, tzdata 2026.6

These are the same versions as the M4 training environment, so pinning introduces no drift.

| Target | Resolves (wheels only) | Clean install + M4 inference |
|---|---|---|
| Linux x86_64 (manylinux_2_28), Python 3.12 | yes | **passed** (2026-12-05, this PC, Python 3.12.16): a fresh environment with only these 10 packages, `xgboost` not importable. It loads the M4 `logistic_regression.joblib` and reproduces all 8,428 recorded M4 validation predictions exactly (max diff 0.0) |
| macOS arm64 (M1), Python 3.12 | yes | **pending:** the backend developer runs the check below on the Mac |
| Linux AMD64 backend image (`python:3.12-slim`) | yes (x86_64 manylinux) | **pending:** DevOps runs the check below inside the image |
| Linux arm64 (Docker's default on an M1 Mac) | yes | Not a production target. The production image should be built with `--platform linux/amd64` |

Check to run on each pending target (Python 3.12). It uses the lock file and a validation-prediction
fixture that M5 will add, and it reads no test or hold-out data:

```bash
python3.12 -m venv /tmp/rt && /tmp/rt/bin/pip install -r ipl_core/requirements-model.lock ./ipl_core
/tmp/rt/bin/python -m ipl_core.model --self-check models/<version>   # load_bundle + compare with recorded predictions
```

The pins are final once both pending rows pass.
