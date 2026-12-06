# ipl_core

Shared Python package for the IPL Live Win Predictor. It parses Cricsheet data, builds match states and
engineers features. Training, evaluation, the backend and replay all use this package, so features are
computed the same way everywhere. Its interfaces are defined in `docs/contracts.md`.

## Parsing Cricsheet matches

```python
from ipl_core.parse import load_match, parse_match

match = load_match("data/fixtures/cricsheet/1082591.json")   # match id = file name
match.excluded_reason       # None if usable, else the primary reason; match.excluded_reasons lists all
match.teams, match.venue    # standardised names (raw names: match.teams_raw, match.venue_raw)
match.innings[1].deliveries # chase deliveries: extras, legality, ball numbers, wickets
```

## Match states and features

```python
from ipl_core import FEATURE_COLUMNS, FEATURE_VERSION   # the nine model inputs, in order; version 2
from ipl_core.states import match_states

states = match_states(match)               # state 0, then one per chase delivery, up to the first terminal state
model_states = [s for s in states if not s.is_terminal]
rows = [s.features() for s in model_states]   # dict in FEATURE_COLUMNS order; refused for terminal states
labels = [s.label for s in model_states]      # 1 if the chasing team won; None for an undecided chase
```

| Module | Contents |
|---|---|
| `ipl_core` | `FEATURE_VERSION` (2), `FEATURE_COLUMNS` |
| `ipl_core.parse` | `parse_match(data, match_id)`, `load_match(path)`, `CricsheetFormatError` |
| `ipl_core.match` | Immutable `Match`, `Innings`, `Delivery`, `Wicket`, `Toss` and the cricket-rule constants |
| `ipl_core.names` | Team and venue alias tables (`standard_team`, `standard_venue`) |
| `ipl_core.states` | `MatchState`, `match_states(match)`: chase states with features, terminal outcome and label |
| `ipl_core.features` | The feature formulas (run rates) and the feature list: the only implementation |
| `ipl_core.splits` | The frozen season → split mapping (`split_for_season`) |
| `ipl_core.model` | `load_bundle`, `load_champion`, `Bundle.predict_proba`: trained-model loading and prediction (needs `ipl_core[model]`) |
| `ipl_core.metrics` | Contract evaluation metrics (match- and state-weighted, calibration, ECE) |
| `ipl_core.chase` | Internal: chase progress, absent-hurt inference and terminal rules (amendments A7, A8) |
| `ipl_core.labels` | **Provisional**: replay `event` labels (proposed amendment A9, to agree with the backend) |

The training datasets are built from these by `ml/build_datasets.py` (see `ml/README.md`).

## Using the trained model (backend)

`ipl_core.model` loads a versioned bundle from `models/` and predicts P(chasing team wins). Install
its runtime with `pip install "./ipl_core[model]"`. That installs numpy, pandas, scikit-learn and joblib
at the exact versions the bundle requires, and no xgboost. `import ipl_core` itself still needs none of
them.

```python
from ipl_core.model import BundleError, load_champion
from ipl_core.parse import load_match
from ipl_core.states import match_states

# At application startup: load once and keep it. If it fails, report not-ready instead of serving.
try:
    bundle = load_champion("models")         # the bundle named by models/champion.json
except BundleError as exc:
    raise SystemExit(f"model not available: {exc}")

match = load_match("data/fixtures/cricsheet/1082591.json")   # or a live or replayed match
for state in match_states(match):
    if state.is_terminal:                     # decided: never sent to the model
        p = 1.0 if state.outcome == "chase_won" else 0.0
    else:
        [p] = bundle.predict_proba(state)     # a MatchState, or state.features(), or a list of either
    ...

bundle.version, bundle.algorithm, bundle.metadata["training"]["seasons"]   # for /version and logs
```

- `bundle.predict_proba(rows)` takes one row or a list of rows and returns a `list[float]` in the same
  order. A row is a `MatchState` or a dict with exactly the nine `FEATURE_COLUMNS` keys; the order of
  keys does not matter.
- `predict_proba` raises `ValueError` for:
  - a terminal state (`runs_remaining`, `balls_remaining` or `wickets_remaining` ≤ 0);
  - missing or extra keys, wrong types, or non-finite values;
  - out-of-range balls (> 120) or wickets (> 10).

  Unseen teams and venues are accepted; the one-hot encoder ignores them.
- `load_bundle(path)` / `load_champion(models_dir)` raise a `BundleError` subclass before unpickling
  anything:
  - `BundleNotFound`: a missing directory, `model.joblib`, `metadata.json` or `champion.json`;
  - `BundleCorrupt`: invalid metadata, a checksum mismatch, or a model that is not a pipeline over
    `FEATURE_COLUMNS`;
  - `IncompatibleBundle`: the bundle format, feature version, feature columns or required library
    versions differ from this installation.
- Bundle layout and the champion pointer: see `models/README.md`.

Ball numbering is derived from delivery order and extras (wides and no-balls are illegal and share the
next legal ball's number); it is checked against Cricsheet's `actual_delivery`. Proposed contract
amendments arising from M2 are in `ml/reports/m2-contract-amendments.md`.

## Development setup (Python 3.12)

```bash
# Python 3.12 in user space (no sudo), if it is not already installed
python3 -m pip install --user uv
uv python install 3.12

# Virtual environment, then an editable install with the test dependencies
uv venv --python 3.12 /path/to/.venv
source /path/to/.venv/bin/activate
# from the repository root; plain pip works too. compat mode keeps `python -m pytest` from importing the
# repository's ipl_core/ project folder instead of the package.
uv pip install -e "./ipl_core[dev,ml]" --config-settings editable_mode=compat

# Tests (snapshot tests run only where data/raw/ holds the recorded archive; skipped otherwise)
pytest ipl_core ml/tests
pytest ipl_core --cov=ipl_core --cov-report=term-missing
```
