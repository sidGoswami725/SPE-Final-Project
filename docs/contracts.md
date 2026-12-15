# Interface contracts

**Status: DRAFT for review (revision 5).** Agreed contracts let ML, backend/frontend and DevOps work
proceed in parallel. Change this file only by pull request, reviewed by both of us; bump the version
noted in the affected section.

**Update 2026-12-11 (quality gate, Task 5):** section 2 "Champion pointer and atomic promotion" and
section 7 now state the approved M5-5 quality-gate rule as implemented (`ml/quality_gate.py`,
`ml/promote.py`, Jenkins stage "Quality gate"). They replace the provisional revision 5 gate rules. The
section 2 bundle format and `metadata.json` example, and the library bullet in section 0, describe the
bundles as `ipl_core.model` loads them today. The other sections are unchanged; the pending revision 6–9
texts remain in `ml/reports/contracts-rev*-text.md`.

**Update 2026-12-14 (amendment A11, between-season retraining; approved 2026-12-15):** a candidate's
training window is configurable within 2008–2023, and a second frozen gate set `validation-v2` (the 2024
and 2025 seasons) compares a candidate trained up to 2023 with the champion. Changed: the test-split row in
section 1, the gate and candidate metadata bullets in section 2, and section 7 (new subsection "Amendment
A11"). The approved M5-5 rule itself (margins, bootstrap, decisions, human approval, first-model and reset
rules) is unchanged.

| Area | Owner | Consumers |
|---|---|---|
| `ipl_core/` (parsing, features, model loading), `ml/`, `data/`, `models/` | ML (Siddharth, remote Linux PC) | backend, training, Jenkins quality gate |
| `backend/app/`, `backend/tests/`, `frontend/` | App (teammate, MacBook) | users, DevOps |
| `Jenkinsfile`, `ansible/`, `k8s/`, Compose, Dockerfiles, ELK | DevOps (Siddharth, Windows/WSL) | everyone |

Rule of thumb: never edit another owner's directory in your branch; ask for the change in a PR comment
or an issue instead.

---

## 0. Python and library baseline

- **Python 3.12** is the baseline for ML training (remote Linux PC), `ipl_core`, the backend, its
  Docker image and the CI test stages. Patch versions may differ; the minor version must be 3.12
  everywhere.
- Dependencies stay **unpinned** until compatibility checks are complete on the remote PC (training)
  and on the Mac/backend environment. Then exact versions are recorded once in
  `ipl_core/pyproject.toml` and reused unchanged by `ml/` and `backend/requirements.txt`.
- Each bundle records in `libraries.required` the exact library versions needed to load it (a Logistic
  Regression bundle: `numpy`, `pandas`, `scikit-learn`, `joblib`; an XGBoost bundle would add `xgboost`).
  The runtime must have exactly these versions; `load_bundle()` enforces this (section 2).
- Migration note: the current backend image, its pinned requirements and `.python-version` use 3.11
  (Phase 1). DevOps moves them to 3.12 when `ipl_core` is first integrated.

---

## 1. `ipl_core` package (feature version 1)

One shared package used by **training, the backend and the quality gate**, so match states and features
are computed identically everywhere (proposal requirement).

- Layout: `ipl_core/pyproject.toml`, code in `ipl_core/ipl_core/`.
- Development install: `pip install -e ./ipl_core`. The backend image installs it with
  `pip install ./ipl_core` (the Docker build context becomes the repository root).

### Public API

```python
from ipl_core import FEATURE_VERSION, FEATURE_COLUMNS
from ipl_core.parse import parse_match          # Cricsheet JSON (dict) -> Match
from ipl_core.states import match_states        # Match -> list[MatchState]  (2nd innings only)
from ipl_core.model import load_bundle          # models/<version>/ -> Bundle

match = parse_match(cricsheet_json)
if match.excluded_reason is None:
    states = match_states(match)
    bundle = load_bundle("models/<version>")
    model_states = [s for s in states if not s.is_terminal]
    probs = bundle.predict_proba([s.features() for s in model_states])  # P(chasing team wins)
```

- `Match`: `match_id`, `season`, `date`, `venue`, `teams`, `toss`, `winner`, `result_type`,
  `scheduled_overs`, `target`, `excluded_reason` (`None` if usable), `deliveries` (both innings).
- `Delivery`: `innings` (1 or 2), `over` (0-based), `ball_in_over` (as in Cricsheet; illegal deliveries
  share the number of the next legal ball), `legal_ball_number` (1–120 within the innings, `None` for
  wides and no-balls), `batting_team`, `bowling_team`, `batter`, `bowler`, `runs_batter`,
  `runs_extras`, `extras_type` (`wides`, `noballs`, `byes`, `legbyes`, `penalty` or `None`),
  `runs_total`, `is_wicket`, `wicket_kind`, `player_out`.
- `MatchState`: the features below plus `match_id`, `state_index` (0 = before the first ball),
  `delivery_seq` (the delivery it follows, `None` for state 0), `is_terminal`, `outcome`
  (`chase_won`, `chase_lost` or `None` while undecided) and `label` (1 if the chasing team won the
  match, 0 if not).

### Innings and legal balls

- A full innings is **20 overs = 120 legal balls**. An over ends after 6 legal balls; wides and no-balls
  are extra deliveries within the same over.
- **Legal ball:** any delivery that is not a wide or a no-ball. Byes and leg-byes are legal.
  `legal_balls_bowled` counts legal balls in the current innings and never exceeds 120.
- An innings can **end early for normal reasons**: the chasing side reaches the target, or 10 wickets
  fall. That is not a reduced-overs match (see "Exclusion rules").

### When states are generated

- One **initial state** (`state_index = 0`) before the first ball of the second innings
  (`runs_remaining = target`, `balls_remaining = 120`, `wickets_remaining = 10`). It is non-terminal
  and its label is valid, so it is **included in training and evaluation** like every other
  non-terminal state.
- Then one state **after every delivery event** in the second innings, **including wides and no-balls**.
  After an illegal delivery `balls_remaining` is unchanged, while `runs_remaining` (and possibly
  `wickets_remaining`, e.g. run-out off a no-ball) can change.
- First-innings deliveries never produce `MatchState`s (the model covers chases only); they appear in
  replay as events without a prediction (section 4).

### Terminal states and zero balls remaining

A state is **terminal** when the chase is decided:

| Condition | `outcome` |
|---|---|
| `runs_remaining <= 0` (target reached) | `chase_won` |
| `wickets_remaining == 0` with `runs_remaining > 0` | `chase_lost` |
| `balls_remaining == 0` with `runs_remaining > 0` | `chase_lost` |

- Terminal states are **excluded from training and evaluation** and are **never passed to the model**.
  Their displayed probability is 1.0 (`chase_won`) or 0.0 (`chase_lost`).
- `required_run_rate` is defined only when `balls_remaining > 0`; for terminal states it is `None`.
  Every non-terminal state has `balls_remaining >= 1`, so no division by zero can reach the model.
- `current_run_rate` is 0.0 while `legal_balls_bowled == 0` (state 0, or wides/no-balls before the first
  legal ball).
- A level score after the final ball (`runs_remaining == 1`) is a tie; tied matches are excluded, so this
  case never appears in usable data.

### Cricket rules (covered by tests with real Cricsheet fixtures)

| Rule | Decision |
|---|---|
| Runs | Team runs include all extras (wides, no-balls, byes, leg-byes, penalty runs). |
| Wickets | Count dismissals; **exclude** `retired hurt` and `retired not out`. `retired out` counts. |
| Target | Cricsheet `innings[1].target.runs` when present, otherwise first-innings total + 1. |
| Super overs | Super-over innings are ignored for states. |
| Team names | Standardised to the current franchise name (e.g. Delhi Daredevils → Delhi Capitals, Kings XI Punjab → Punjab Kings); the mapping lives in `ipl_core` and is tested. |
| Venue names | Standardised (merge spelling and city variants); unknown venues keep their raw name. |
| Season | Integer year of the match date (Cricsheet's `2020/21` becomes 2020). |

### Exclusion rules

Decided from **match metadata**, never from how many balls an innings lasted:

| `excluded_reason` | Cricsheet evidence |
|---|---|
| `no_result` | `info.outcome.result == "no result"` (includes abandoned matches) |
| `tie` | `info.outcome.result == "tie"` (decided by super over or otherwise) |
| `dls_or_revised_target` | `info.outcome.method` present (e.g. `D/L`, `DLS`, `VJD`) |
| `reduced_overs` | `info.overs` present and less than 20, **or** `innings[1].target.overs` present and less than 20 |
| `incomplete_data` | fewer than two regular innings, or a delivery that cannot be parsed |

An innings that ends early because the target was reached or the side was bowled out is **not**
excluded. If `info.overs` is missing, the match is treated as a standard 20-over match unless another
rule applies. Excluded matches are counted by reason in each dataset manifest.

### Match state features

| Feature | Type | Definition |
|---|---|---|
| `runs_remaining` | int | target − 2nd-innings runs so far |
| `balls_remaining` | int | 120 − legal balls bowled in the 2nd innings |
| `wickets_remaining` | int | 10 − wickets fallen |
| `current_run_rate` | float | runs / (legal balls bowled / 6); 0.0 when no legal ball has been bowled |
| `required_run_rate` | float | runs_remaining / (balls_remaining / 6); non-terminal states only |
| `batting_team` | str | standardised chasing team |
| `bowling_team` | str | standardised defending team |
| `venue` | str | standardised venue |
| `season` | int | year |

`FEATURE_COLUMNS` lists exactly these nine names in this order. `target` is **not** a model feature;
it is kept on every `MatchState` and in the API as match metadata.

**Training and evaluation use every non-terminal state**, including the initial chase state, and no
terminal state.

### Data splits (by match date, never by delivery)

| Split | Seasons | Used for |
|---|---|---|
| Train | ≤ 2022 | Fitting models |
| Validation | 2023 | Model selection, hyper-parameters, **the quality gate's frozen evaluation set** |
| Test | 2024–2025 | **Final evaluation only.** Never used for selection, tuning or the quality gate. Reported once per release candidate in the final report. **Exception (A11, section 7):** after the champion's one-time M4 test, these seasons became the frozen gate set `validation-v2` for between-season retraining; they are never training data. |
| Extra hold-out | 2026 (if present) | Not used until the final report; optional extra evaluation |

The exact boundaries are recorded in each bundle's metadata.

### Metrics

States from one match are strongly correlated, so every evaluation reports both views:

- **Match-weighted (primary):** compute the metric for each match over that match's non-terminal
  states, then take the plain mean of the per-match values. Every match counts equally, so long chases
  do not dominate.
- **State-weighted (secondary):** the metric over all non-terminal states pooled together.

Each reported metric set includes `log_loss`, `brier` and `accuracy` (threshold 0.5) in both views,
plus `n_matches` and `n_states`. Calibration uses 10 equal-width probability bins over states and
reports per bin: count, mean predicted probability and observed win rate.

---

## 2. Model bundle (bundle format version 1)

```
models/<version>/
  model.joblib      # scikit-learn Pipeline: preprocessing (one-hot, handle_unknown="ignore") + estimator
  metadata.json
models/champion.json
```

- `<version>` = `<YYYYMMDD>-<lr | xgb>-<first 12 hex digits of the model file's SHA-256>`, where the date is the
  training date, e.g. `20261205-lr-3c091d5c8cc8`.
- XGBoost is used through its scikit-learn API inside the same Pipeline, so both algorithms load
  identically. `joblib` files are only ever loaded from this repository (pickle is not safe for
  untrusted files).
- Bundles are never edited or overwritten after commit. A bundle referenced by `champion.json` (including
  `previous`), or by any image that may still be deployed, is never deleted.
- A bundle promoted through the quality gate also contains `gate-report.json`, the report the promotion
  was based on (section 7).

`metadata.json` (placeholders shown in angle brackets). The fields marked **(gate)** are read by the
quality gate; `load_bundle()` requires `bundle_format`, `version`, `algorithm`, `model_sha256`,
`feature_version`, `feature_columns` and `libraries.required`:

```json
{
  "bundle_format": 1,
  "version": "<YYYYMMDD>-<lr | xgb>-<sha12>",
  "algorithm": "<logistic_regression | xgboost>",
  "model_file": "model.joblib",
  "model_sha256": "sha256:<hex of model.joblib>",
  "feature_version": 2,
  "feature_columns": ["runs_remaining", "balls_remaining", "..."],
  "output": "P(chasing team wins) = predict_proba(...)[:, 1]; model classes [0, 1]",
  "training": {"seasons": [2008, 2022], "matches": "<int>", "states": "<int>", "trained_on": "<YYYY-MM-DD>",
               "experiment": "<m4 | candidate>", "params": {"scaler": "<standard | quantile>", "C": "<float>"},
               "weighting": "<state | match_balanced>", "seed": "<int>"},
  "base_rate": {"p": "<float>", "chase_wins": "<int>", "training_matches": "<int>"},
  "split": {"train_until": 2022, "validation": [2023], "test": [2024, 2025]},
  "dataset": {"source": "cricsheet ipl_json", "checksum": "sha256:<snapshot archive>",
              "states_manifest_sha256": "sha256:<M3 states manifest>"},
  "libraries": {"required": {"numpy": "<x.y.z>", "pandas": "<x.y.z>", "scikit-learn": "<x.y.z>", "joblib": "<x.y.z>"},
                "training_environment": {"python": "3.12.<patch>", "...": "<recorded for information only>"}}
}
```

- **(gate)** `training.seasons` and `split.train_until`: the gate refuses a bundle trained on any season from
  the first season of the evaluation set in use onwards (leakage): 2023 or later for `validation-v1`, 2024 or
  later for `validation-v2` (A11). `base_rate.p`: the first-model and reset rule. `model_sha256`: identity in the gate report.
- **The M4 champion** (`ml/package_bundle.py`, a byte copy of the M4 model) also has
  `training.config_id`, `historical_m4_results` (its 2023 validation and one-time 2024–2025 test results,
  copied from the M4 records and never recomputed) and `source` (checksums of those records, packaging
  time and commit).
- **A candidate** (`ml/train_candidate.py`) also has `training.window` (the configured
  `training_seasons`), `training.split` (`"train"`, or `"train+validation"` for a window ending in 2023),
  `trained_at`, `config`, `config_file`, `config_sha256` and `max_iter`; `split.gate_eval_set` (the
  frozen set named by its configuration, and its seasons); `dataset.train_csv_sha256`,
  `split_files_sha256`, `training_match_ids_sha256`, `eval_set`, `eval_set_seasons` and
  `eval_set_overlap` (always 0); `reproducibility` (`training_commit`, `code_dirty`, and the two
  determinism checks: a second fit and the reloaded file give identical predictions); and `evidence`
  (`independent_test: null`: a candidate has no independent test result and is never evaluated on 2026).

`load_bundle()` **refuses**, with a typed error, before the model file is unpickled: a missing bundle
directory or file (`BundleNotFound`); unreadable or incomplete metadata, an unknown algorithm or a
`model_sha256` mismatch (`BundleCorrupt`); a different `bundle_format`, `feature_version` or
`feature_columns`, or any library in `libraries.required` missing or at another version
(`IncompatibleBundle`). After loading, the model must be a fitted Pipeline whose `feature_names_in_` equal
`FEATURE_COLUMNS` and whose classes are `[0, 1]`.

**First bundle:** the M4 Logistic Regression model was packaged unchanged as `20261205-lr-3c091d5c8cc8`;
no stub bundle is used.

### Champion pointer and atomic promotion

`models/champion.json`:

```json
{"version": "<bundle version>", "previous": "<bundle version or null>",
 "promoted_at": "<ISO-8601 UTC timestamp>", "promoted_by": "ml/promote.py (quality gate)",
 "promotion_pr": "<PR number or null>",
 "gate": {"mode": "<compare | first_model | reset>", "result": "passed",
          "outcome": "<non_inferior | inconclusive | first_model>", "human_approval": "<bool>",
          "eval_set": "validation-v1", "eval_set_checksum": "sha256:<hex>",
          "report": "gate-report.json", "report_sha256": "sha256:<hex>"},
 "reset_reason": "<text, only when mode is reset; otherwise null>"}
```

- **Only `ml/promote.py` writes a new champion, and only after the candidate passes the quality gate**
  (section 7). It adds the candidate bundle as `models/<version>/` together with its `gate-report.json`,
  then replaces `champion.json`. A rejected candidate, an inconclusive result without explicit human
  approval, or any error leaves `models/` and `champion.json` unchanged.
- The promotion reaches `main` as a reviewed commit (or PR) containing the new bundle and
  `champion.json`. A commit is atomic: readers see either the old or the new pointer, never a partial one.
  Jenkins never writes to GitHub, so it needs no GitHub write token.
- Every build of `main` re-runs the gate on the committed champion before any image is built (section 7,
  "CI flow"), then builds, pushes and deploys it, so the new champion goes live through a verified
  rolling update.
- The pointer set before the gate existed (`20261205-lr-3c091d5c8cc8`, written by
  `ml/package_bundle.py --set-champion`) has no `gate` record; the gate checks it with the first-model
  rule.
- Any tool that writes `champion.json` on disk writes a temporary file in the same directory, validates
  it (the bundle exists, its metadata parses, `load_bundle()` accepts it), then replaces the target with
  an atomic rename (`os.replace`). An interrupted write leaves the previous file intact.
- The backend reads `champion.json` once at startup. If it is missing, invalid or names a bundle that
  fails `load_bundle()`, the backend stays **not ready**, so Kubernetes keeps the previous version
  serving.
- `previous` makes the last good champion explicit for rollback (revert the commit, or redeploy the
  previous image tag).

---

## 3. Replay data

- `data/replay/` holds **original Cricsheet JSON files** for a curated set of usable matches (target:
  ~20 from the 2024–2025 seasons), plus `data/replay/index.json` listing their `match_id`s. Replay only
  displays predictions; it is not evaluation, so using test-season matches here does not affect the
  untouched test metrics.
- The backend parses them with `ipl_core` at startup, so replay uses exactly the training pipeline.
- Cricsheet data is licensed ODC-BY: `data/README.md` carries the attribution.
- Full raw datasets are never committed (see `data/manifest.yaml` and the download script).

---

## 4. HTTP API (API version 1)

Probes and operational endpoints stay at the root; application endpoints live under `/api`. The
frontend calls `/api/...` on the same origin (nginx forwards `/api` to the backend), so no CORS setup.

| Method and path | Purpose |
|---|---|
| `GET /health` | Liveness/readiness (existing). `{"status": "ok"}` |
| `GET /version` | Build info (existing) **plus** `model_version` and `feature_version` |
| `GET /api/matches` | List replayable matches |
| `GET /api/matches/{match_id}` | Match details |
| `GET /api/matches/{match_id}/replay` | Full ball-by-ball timeline with win probabilities |
| `POST /api/predict` | Probability for one match state |

### `GET /api/matches`

```json
{"matches": [{"match_id": "<cricsheet id>", "date": "<YYYY-MM-DD>", "season": "<int>",
              "teams": ["<team A>", "<team B>"], "venue": "<venue>",
              "winner": "<team>", "target": "<int>"}]}
```

### `GET /api/matches/{match_id}/replay`

The timeline contains every delivery of both innings plus two markers. Entries differ by `kind`:

| `kind` | When | `state` | `win_probability` |
|---|---|---|---|
| `delivery` in innings 1 | each first-innings delivery | `null` | `null` (score and wickets only) |
| `innings_break` | between innings | `null` | `null`; carries `target` |
| `chase_start` | before the first chase ball (state 0) | features | model probability |
| `delivery` in innings 2, undecided | each chase delivery, including wides/no-balls | features | model probability |
| `delivery` in innings 2, terminal | the delivery that decides the chase | `null` | 1.0 or 0.0, with `outcome` |

```json
{
  "match_id": "<cricsheet id>",
  "data_source": "historical",
  "model_version": "<bundle version>",
  "chasing_team": "<team>",
  "defending_team": "<team>",
  "target": "<int>",
  "timeline": [
    {"seq": 1, "kind": "delivery", "innings": 1, "over": 0, "ball_in_over": 1, "legal_ball_number": 1,
     "batting_team": "<team>", "event": "0", "batter": "<name>", "bowler": "<name>",
     "score": 0, "wickets": 0, "state": null, "win_probability": null},
    {"seq": "<n>", "kind": "innings_break", "innings": null, "target": "<int>",
     "state": null, "win_probability": null},
    {"seq": "<n+1>", "kind": "chase_start", "innings": 2, "score": 0, "wickets": 0,
     "state": {"runs_remaining": "<int>", "balls_remaining": 120, "wickets_remaining": 10,
               "current_run_rate": 0.0, "required_run_rate": "<float>"},
     "win_probability": "<float>"},
    {"seq": "<n+2>", "kind": "delivery", "innings": 2, "over": 0, "ball_in_over": 1, "legal_ball_number": null,
     "batting_team": "<team>", "event": "wd", "batter": "<name>", "bowler": "<name>",
     "score": 1, "wickets": 0,
     "state": {"runs_remaining": "<int>", "balls_remaining": 120, "wickets_remaining": 10,
               "current_run_rate": 0.0, "required_run_rate": "<float>"},
     "win_probability": "<float>"}
  ]
}
```

- `win_probability` = probability that the **chasing team** wins.
- `event` is a short label: `"0"`–`"6"`, `"W"` (wicket), `"wd"`, `"nb"`, `"b"`, `"lb"`, combined like
  `"nb+4"` or `"W+1"`.
- Unknown `match_id` → `404 {"detail": "match not found"}`. A match that is not replayable (excluded)
  is not listed and also returns `404`.

### `POST /api/predict`

Request: the `FEATURE_COLUMNS` values. Response:
`{"win_probability": "<float>", "model_version": "<bundle version>", "feature_version": 1}`. Invalid
input → `422` (FastAPI validation format). A terminal state (e.g. `balls_remaining == 0` or
`runs_remaining <= 0`) is answered with 1.0/0.0 and `"terminal": true`, without calling the model.

### Replay playback and connection states (frontend)

Replay is historical, so the UI models **playback** and **connection**, not data freshness.

Playback state:

| State | Meaning |
|---|---|
| `idle` | No match selected |
| `loading` | Fetching the replay timeline |
| `ready` | Timeline loaded, positioned at the start |
| `playing` | Simulated-live: advancing on a timer (default 1 delivery per second, speed adjustable) |
| `paused` | Stopped by the user; manual step forward/back and seeking allowed |
| `finished` | Reached the end of the timeline |
| `error` | The timeline could not be loaded (message and retry action shown) |

Connection state (from a lightweight `GET /health` poll every 10 s and the result of API calls):

| State | Meaning |
|---|---|
| `connected` | Last request succeeded |
| `reconnecting` | A request failed; retrying with back-off |
| `offline` | Several consecutive failures; an already loaded timeline keeps playing, new matches cannot be loaded |

While `playing`, the UI shows a visible **"SIMULATED LIVE — replay of &lt;match date&gt;"** badge; in other
states it shows **"HISTORICAL REPLAY"**. It never presents a replay as a live match.

---

## 5. Backend configuration

| Environment variable | Default | Meaning |
|---|---|---|
| `MODEL_DIR` | `/app/models` | Directory containing bundles and `champion.json` |
| `MODEL_VERSION` | value in `champion.json` | Bundle to load (set by deployment to pin a specific version) |
| `REPLAY_DATA_DIR` | `/app/data/replay` | Replay matches |
| `LOG_FORMAT` | `json` | `json` (for ELK) or `text` (local development) |
| `GIT_COMMIT`, `BUILD_TIME` | baked into the image | Existing |

The backend fails readiness (non-200 `/health`) if the model or replay data cannot be loaded, so a
broken release never receives traffic (rolling updates keep the previous version serving).

No secrets are needed by the application in version 1. CI secrets live only in **Jenkins
Credentials** (section 7), never in this repository.

---

## 6. Log format (for ELK)

With `LOG_FORMAT=json`, every log line is one JSON object on stdout:

```json
{"ts": "<ISO-8601 UTC timestamp, milliseconds, Z>", "level": "INFO", "service": "ipl-backend",
 "instance": "<pod name>", "git_commit": "<sha>", "logger": "ipl_backend", "event": "http_request",
 "message": "GET /api/matches/{match_id}/replay 200", "method": "GET",
 "route": "/api/matches/{match_id}/replay", "path": "/api/matches/<id>/replay",
 "status": 200, "latency_ms": "<float>", "request_id": "<X-Request-ID from Nginx, or a uuid>",
 "model_version": "<bundle version>"}
```

Common to every line: `ts`, `level`, `service`, `instance`, `git_commit`, `logger`, `event`, `message`.
Additional events: `"model_loaded"` (`model_version`, `feature_version`); `"prediction"` (`prediction_type`,
`match_id`, `teams`, `venue`, `win_probability`, `model_version`, `latency_ms`, `request_id`; for
`POST /api/predict` and each Simulated Live start / advance / state); `"replay_served"` (the same fields with
`n_timeline_entries` instead of `win_probability`; one event per replay, not per ball); `"startup_error"`
(`component`); and the startup events `matches_loaded`, `simulated_live_loaded`, `simulated_live_unavailable`.
`latency_ms` of `http_request` is the whole request; that of `prediction` and `replay_served` is the model work.
Successful `/health` and `/version` requests (probes) are not logged.

Never logged: query strings, request and response bodies, headers, Simulated Live cursors and session ids,
secrets. `path` only for requests that matched a route. Free-text team and venue names from
`POST /api/predict` appear only if they are names of loaded matches, otherwise as `"other"`. Details:
backend/README.md, "Logging". Kibana dashboards are built on these field names, so renaming a field is a
contract change.

---

## 7. Quality gate (approved rule M5-5; implemented 2026-12-11)

### Frozen evaluation set

- `data/eval/validation-v1/` holds the **74 original Cricsheet JSON files of the 2023 season**, copied
  byte for byte from the recorded snapshot by `ml/freeze_eval_set.py`, plus `manifest.json` (source
  checksums, per-file SHA-256, the set checksum, `matches` / `usable` / `undecided` and exclusion counts by
  primary reason) and a `README.md` with the attribution. 71 matches are usable (8,428 non-terminal states).
- **Purpose: a development-validation / regression set.** These are the matches used to select the M4
  model, so gate results on it are operational comparisons, **not independent evaluation evidence**.
- The gate pins the set checksum in code, verifies every file and the file list, refuses any match outside
  2023, computes states with the installed `ipl_core` (identical to the M3 validation rows), and fails with
  an error if the usable or exclusion counts differ from the manifest (that would be an `ipl_core` rule
  change, which needs a contract change).
- The set is never modified; a new set gets a new directory name.
- The 2024–2025 test seasons and the 2026 season are **not** part of it (section 1). The gate never reads
  the 2026 season.
- **`data/eval/validation-v2/` (A11)** holds the **145 original Cricsheet JSON files of the 2024 and 2025
  seasons**, frozen the same way (`python ml/freeze_eval_set.py --name validation-v2`). 138 matches are
  usable (15,941 non-terminal states, identical to the M3 test rows); 7 are excluded (DLS or revised target
  1, no result 3, reduced overs 2, tie 1). Set checksum
  `sha256:b3438a548c5db9bbb53749403e232935e7c74cf9eec23413c60fe8765f035a0b`. It is used only with
  `--eval-set validation-v2` (see "Amendment A11"); `validation-v1` stays the default.
- Every registered set (`quality_gate.EVAL_SETS`) has its name, seasons and checksum pinned in code; the
  gate refuses an unregistered name, a set whose manifest carries another name, and any match outside the
  set's seasons.

### Gate rules

The gate (`ml/quality_gate.py`) scores the **candidate** and the **champion** on the frozen set through
`Bundle.predict_proba`. **Primary metrics:** match-weighted log-loss and Brier score (section 1).
Accuracy, state-weighted metrics and ECE are reported and never decide.

**Leakage guard:** a bundle whose `training.seasons` or `split.train_until` reaches the first season of the
evaluation set in use (2023 for `validation-v1`, 2024 for `validation-v2`) is refused as an error: the gate
would score it on its own training matches. The check applies to the candidate and the champion. Candidates
are trained on their configured window (`ml/train_candidate.py`): within the training and validation
splits (2008–2023), ending before the first season of the frozen set their configuration names, with no
frozen-set match among their rows.

**Compare mode (a champion exists and loads):**
- **Bootstrap:** for each primary metric, the per-match difference d = candidate − champion over the
  usable matches of the frozen set in use (71 for `validation-v1`, 138 for `validation-v2`); mean and 95%
  percentile interval [lo, hi] from **2000 paired resamples of matches**,
  fixed seed 20261205, recorded in the report.
- **Margins:** δ = **0.005** for match-weighted log-loss and δ = **0.002** for match-weighted Brier.
- **Classification per metric:** **non-inferior** if hi ≤ δ; otherwise **regression** if lo > 0;
  otherwise **inconclusive**.
- **Decision:**
  - non-inferior on both metrics → `passed (non-inferior)`: **promoted automatically**;
  - a regression on either metric → `failed (regression)`: **rejected automatically**;
  - otherwise inconclusive: `passed (inconclusive)` if every inconclusive metric's mean difference is ≤ δ,
    else `failed (inconclusive)`. A `passed (inconclusive)` result is **never promoted automatically**:
    it needs explicit human approval (`ml/promote.py --accept-inconclusive`), recorded as
    `gate.human_approval: true` and `gate.outcome: "inconclusive"` in `champion.json`.
- A candidate whose predictions on the set equal the champion's (within 1e-12) is `failed (no change)`.

**First-model mode (no `champion.json`):** the candidate must beat a **base-rate predictor** on the frozen
set by **at least 10% in both** match-weighted log-loss **and** match-weighted Brier score.

- Base rate: `p = chasing-team wins / total eligible training matches`, counted over the candidate's
  **training-season matches that pass the exclusion rules** (section 1), one count per match. The gate reads
  it from the candidate bundle's `base_rate.p`, computed at training time.
- The base-rate predictor outputs `p` for every non-terminal state; its metrics are computed exactly
  like the candidate's. `p`, both metric sets and a bootstrap interval against the base rate (information
  only) are recorded in the gate report.

**Reset mode (a champion exists but can no longer be loaded, e.g. after a feature-version or library
change):** the same 10% base-rate requirement applies. Reset is never automatic and has no
environment-variable or parameter bypass: `ml/promote.py` stops with an error when the current champion
cannot be loaded. A reset happens only through an explicit reset PR that:

- states the reason in the PR description and in `champion.json` (`reset_reason`, `gate.mode: "reset"`);
- includes validation evidence: the gate report for the candidate, and the error showing why the old
  champion cannot be loaded;
- has **one independent approval** from the person who did not open it.

**Report and exit codes:** every run writes a JSON report (eval set name, checksum and purpose statement;
both bundles; seed and resamples; each metric's mean difference, interval, margin and classification;
result, outcome and label). It never describes the result as independent validation. Exit codes: 0 passed,
1 failed, 2 error (invalid set or bundle, leakage, missing files), 3 passed but inconclusive (needs human
approval). On failure or error nothing is promoted and the deployed champion stays in place.

### Amendment A11: between-season retraining (proposed 2026-12-14, approved 2026-12-15)

The champion has been trained on 2008–2022 only. A11 lets a candidate add a completed season and be compared
with the champion on later seasons that neither model was trained on.

- **Training window:** `training_seasons: [first, last]` in the candidate configuration replaces
  `training_split`. Allowed seasons are those of the training and validation splits (2008–2023); the test
  seasons (2024–2025) and the 2026 hold-out are never training data. The window must end before the first
  season of the configuration's frozen set, its first and last seasons must have rows, and no frozen-set
  match may be among the rows. `ml/configs/candidate-lr.yaml` keeps the champion's window (2008–2022, gated
  on `validation-v1`) and still reproduces the champion exactly.
- **The demonstration candidate:** `ml/configs/candidate-lr-2008-2023.yaml`, the champion's configuration
  with only the window changed to 2008–2023 (no setting tuned), gated against the champion on
  `validation-v2` with the unchanged M5-5 rule:
  `python ml/promote.py ml/outputs/candidates/<version> --eval-set validation-v2 [--dry-run]`.
- **Limitations, to be stated wherever a `validation-v2` result is shown:**
  - 2024–2025 were the champion's one-time M4 test seasons, and their results were reported before this set
    existed. A gate result on `validation-v2` compares models operationally; it is **not independent
    evaluation evidence**.
  - A candidate promoted on `validation-v2` has **no untouched test season left**: 2026 was used by the
    M8.2 evaluation and the M8.2.1 adaptation experiment.
  - The 2024–2025 matches are not training data for this candidate, so a later retrain that adds them
    needs another, later frozen set (a new name and a new amendment).
  - A candidate trained on 2023 serves Historical Replay of 2023 matches in-sample, as the champion
    already does for 2008–2022.
- **Training never promotes.** A candidate is trained either on the ML machine or by the manually triggered
  Jenkins job `ipl-ml-retrain` (`ci/retrain.Jenkinsfile`, see "CI flow"). A completed training run never
  changes the champion: the candidate is staged in the gitignored `ml/outputs/candidates/`, and
  `ml/promote.py` writes `models/` only on a pass and only when run without `--dry-run`. A `failed` result
  (regression, `failed (inconclusive)` or no change) or an error leaves `models/` and `champion.json`
  unchanged, and a `passed (inconclusive)` result needs explicit human approval (`--accept-inconclusive`).
  Promotion is a human step, and every promotion reaches `main` only as a reviewed change (section 2).
- **The deployment pipeline verifies; it never trains or promotes.** Its Quality gate stage re-checks the
  committed champion (`--check-champion`, see "CI flow") and stops the build before any image is built or
  deployed if the champion does not pass.

### CI flow

- Jenkins runs the single `main` pipeline (`Jenkinsfile`, `docs/jenkins.md`): checkout, tests,
  **Quality gate**, image build, Docker Hub push, Ansible/Kubernetes deployment.
- **Quality gate stage:** in the backend test image, `python ml/quality_gate.py --check-champion`. The
  champion named by `models/champion.json` must load and pass the gate that admitted it: a compare-mode
  promotion is re-compared with `previous` (which must still be in `models/`) and must reproduce the
  recorded outcome (an inconclusive outcome must record the human approval), the recorded evaluation-set
  checksum and gate-report checksum must match; a first-model or reset promotion, or a pointer without a
  `gate` record, is checked with the first-model rule. The check uses the frozen set named in the
  champion's `gate.eval_set` (`validation-v1` when there is no gate record), so the Jenkins command does not
  change when a champion is promoted on `validation-v2`. Any failure stops the build before images are
  built, published or deployed. The report is archived.
- The `main` pipeline never trains or promotes; its gate stage only reads.
- **Retraining job** `ipl-ml-retrain` (`ci/retrain.Jenkinsfile`; amendment A11): a separate job, started by
  hand, with no webhook and no credentials. On the same agent it checks out a branch or commit, rebuilds the
  processed dataset from the recorded snapshot, verifies the frozen set named in the candidate's
  configuration, trains one candidate, and runs the unchanged gate with
  `ml/promote.py <candidate> --eval-set <set> --dry-run`. Builds end as follows:
  - **Rejected** (exit 1) or **gate error** (exit 2): the build fails.
  - **`passed (inconclusive)`** (exit 3): the build is unstable, and the result needs explicit human approval.
  - **Pass** (exit 0): the build succeeds, and nothing is promoted.

  Every build archives the candidate and the reports, and checks that `models/` and `champion.json` are
  byte-identical to the checkout. Promotion stays the human step above.
- Multibranch PR builds with a required GitHub status check are a **deferred enhancement**; until then
  the promotion commit is reviewed before it is pushed to `main`, and the gate stage blocks deployment of
  a champion that does not pass.
- **Credentials** are stored in **Jenkins Credentials** (used through `withCredentials`) or, with the
  `SECRETS_FROM=vault` build parameter, in development-mode **HashiCorp Vault** (AppRole, read-only policy,
  `docs/vault.md`), and are never printed to logs:

  | ID | Kind | Purpose |
  |---|---|---|
  | `dockerhub-credentials` | Username + access token (existing) | Push images from `main` builds |
  | `github-status-token` | Fine-grained GitHub token, this repository only: Commit statuses (write), Contents (read), Pull requests (read), Metadata (read) | Multibranch PR discovery and reporting the required status check |

  The GitHub token (needed only for the deferred multibranch PR builds) cannot push code or merge, so
  promotion stays a reviewed change made by `ml/promote.py` (section 2). The Docker Hub credentials and
  `SIMULATION_SECRET` can also come from Vault (`secret/ipl/ci/dockerhub`, `secret/ipl/app/simulation`)
  without changing this workflow.
- Deployment must never leave a broken release serving traffic: the rolling update keeps the previous
  pods until new ones are Ready, the backend reports not-ready if its model or data fail to load, and
  `rollout_verify` checks rollout, readiness and the served model version.
- **Basic automated rollback (core scope):** if the deployment or its verification fails, the
  deployment automatically rolls back to the previous working Deployment revision, then verifies that
  the previous version is healthy (ready replicas, `/health`, expected `/version` commit and model
  version), and the pipeline still fails so the bad release is visible. Until this is implemented
  (milestone 4), a failed rollout already leaves the previous pods serving.
- More sophisticated rollback policies and extensive failure-recovery features are **deferred
  enhancements**.
