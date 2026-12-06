# backend

FastAPI service for the IPL Live Win Predictor (contract revision 5 section 4, with the revision 6
amendments). It lists historical IPL matches and serves each match's ball-by-ball timeline with the chasing
team's win probability from the champion model. It also predicts a single match state.

**Historical, not live.** Every match is historical Cricsheet data. Replay responses say
`"data_source": "historical"`. "Simulated live" is a playback mode in the frontend: it steps through a
historical timeline on a timer and is labelled as a replay. Nothing here is a live feed.

Parsing, match states, features, delivery labels, the chase rules and prediction all come from
`ipl_core`. The backend does not reimplement them.

## Run locally (Python 3.12)

From the repository root:

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt        # FastAPI, Uvicorn, ./ipl_core[model] (pinned ML runtime)
uvicorn app.main:app --app-dir backend --reload
# http://127.0.0.1:8000/health; interactive docs at http://127.0.0.1:8000/docs
```

At startup the app does two things once:
- It loads the model bundle, the one named by `models/champion.json` unless `MODEL_VERSION` pins another.
- It parses every Cricsheet JSON file in the replay data directory. With the full snapshot, this takes
  about 2 s.

The model is never reloaded per request. If loading fails, the app still starts, `/health` answers 503
with the reason, and the model-dependent endpoints answer 503.

| Environment variable | Default | Meaning |
|---|---|---|
| `MODEL_DIR` | `<repo>/models` | Bundles and `champion.json` |
| `MODEL_VERSION` | unset (use the champion) | Pin a bundle by directory name |
| `REPLAY_DATA_DIR` | `<repo>/data/raw/ipl_json` | Cricsheet JSON files; the match id is the file name |
| `GIT_COMMIT` | unset, reported as `null` | Set by the image build; shown by `/version` |
| `BUILD_TIME` | unset, reported as `null` | Set by the image build; shown by `/version` |

`data/raw/` exists only on the training machine (see `data/README.md`). Elsewhere, point
`REPLAY_DATA_DIR` at a directory of Cricsheet files. For example, the tracked fixtures:
`REPLAY_DATA_DIR=data/fixtures/cricsheet`. In containers the contract's paths are `/app/models` and
`/app/data/replay`, so set both variables.

Served matches:
- Only matches that `ipl_core` marks usable are served. This excludes ties, no-results, DLS and
  reduced-overs matches, and incomplete records.
- Only seasons 2008–2025 are served. The 2026 hold-out season is never served.

## Contract endpoints

| Method and path | Result |
|---|---|
| `GET /health` | `status`, `model_loaded`, `model_version`, `feature_version`, `matches_loaded`, errors. 200 when ready, else 503 |
| `GET /version` | `git_commit`, `build_time`, `model_version`, `feature_version` |
| `GET /api/matches?season=&team=` | Replayable matches, newest first. Both filters are optional; `team` is case-insensitive |
| `GET /api/matches/{match_id}` | Match metadata (toss, result, target, teams) and a summary of each innings |
| `GET /api/matches/{match_id}/replay` | The complete ball-by-ball timeline of both innings with win probabilities |
| `POST /api/predict` | The win probability of one match state |

### `GET /version`

```json
{"git_commit": "3490afa", "build_time": null, "model_version": "20261205-lr-3c091d5c8cc8", "feature_version": 2}
```

- `git_commit` and `build_time` come from `GIT_COMMIT` and `BUILD_TIME`; each is `null` when unset.
  Nothing is guessed.
- `model_version` and `feature_version` come from the loaded bundle's metadata.
- Without a model, `model_version` is `null` and `feature_version` is `ipl_core.FEATURE_VERSION`.

### `POST /api/predict`

The request is exactly the nine `ipl_core.FEATURE_COLUMNS`, with strict JSON types. Integers must be JSON
integers, strings must be strings, and no other keys are allowed.

```json
POST /api/predict
{"runs_remaining": 60, "balls_remaining": 36, "wickets_remaining": 6, "current_run_rate": 8.5,
 "required_run_rate": 10.0, "batting_team": "Mumbai Indians", "bowling_team": "Chennai Super Kings",
 "venue": "Wankhede Stadium, Mumbai", "season": 2025}

200 {"win_probability": 0.5879, "model_version": "20261205-lr-3c091d5c8cc8", "feature_version": 2,
     "terminal": false, "outcome": null}
```

- **Terminal states never reach the model.** Whether a state is terminal, and its outcome, are decided by
  `ipl_core`'s chase rule, checked in this order:

  | Condition | Outcome |
  |---|---|
  | `runs_remaining <= 0` | `chase_won` |
  | `wickets_remaining == 0` | `chase_lost` |
  | `balls_remaining <= 0` | `chase_lost` |

  The answer is exactly 1.0 or 0.0, with `"terminal": true` and the outcome. For example,
  `{"runs_remaining": -3, ..., "required_run_rate": null}` gives `{"win_probability": 1.0, ...,
  "terminal": true, "outcome": "chase_won"}`.
- **422, in FastAPI's validation format, for:**
  - a missing or extra key, or a wrong type;
  - `balls_remaining` > 120, or `wickets_remaining` outside 0–10;
  - negative or non-finite rates, or a season before 2008;
  - an undecided state without `required_run_rate`, or with one that contradicts `runs_remaining` and
    `balls_remaining` by more than 0.01 (rounding to two decimals is accepted);
  - a tie: level scores (`runs_remaining == 1`) when the chase ends. The contract excludes ties, and
    their outcome cannot be known from the features.
- Teams and venues the model has never seen are accepted.
- `current_run_rate` cannot be cross-checked, because the request does not include the target.

### `GET /api/matches/{match_id}/replay`

```json
{"match_id": "1473453", "data_source": "historical", "model_version": "20261205-lr-3c091d5c8cc8",
 "chasing_team": "Mumbai Indians", "defending_team": "Lucknow Super Giants", "target": 204,
 "timeline": [
  {"seq": 1, "kind": "delivery", "innings": 1, "over": 0, "ball_in_over": 1, "legal_ball_number": 1,
   "batting_team": "Lucknow Super Giants", "event": "2", "batter": "MR Marsh", "bowler": "TA Boult",
   "score": 2, "wickets": 0, "state": null, "win_probability": null, "outcome": null,
   "delivery": {"runs_batter": 2, "runs_extras": 0, "runs_total": 2, "extras": {}, "wickets": []}},
  ...
  {"seq": 129, "kind": "innings_break", "innings": null, "target": 204, "state": null, "win_probability": null},
  {"seq": 130, "kind": "chase_start", "innings": 2, "score": 0, "wickets": 0,
   "state": {"runs_remaining": 204, "balls_remaining": 120, "wickets_remaining": 10,
             "current_run_rate": 0.0, "required_run_rate": 10.2},
   "win_probability": 0.1815},
  {"seq": 131, "kind": "delivery", "innings": 2, "over": 0, "ball_in_over": 1, "legal_ball_number": 1,
   "batting_team": "Mumbai Indians", "event": "2", "batter": "WG Jacks", "bowler": "SN Thakur",
   "score": 2, "wickets": 0,
   "state": {"runs_remaining": 202, "balls_remaining": 119, "wickets_remaining": 10,
             "current_run_rate": 12.0, "required_run_rate": 10.18},
   "win_probability": 0.2706, "outcome": null, "delivery": {...}},
  ...
  {"seq": 254, "kind": "delivery", "innings": 2, "over": 19, "ball_in_over": 6, "legal_ball_number": 120,
   "event": "0", "score": 191, "wickets": 5,
   "state": {"runs_remaining": 13, "balls_remaining": 0, "wickets_remaining": 5,
             "current_run_rate": 9.55, "required_run_rate": null},
   "win_probability": 0.0, "outcome": "chase_lost", "delivery": {...}}
 ]}
```

| `kind` | When | `state` | `win_probability` |
|---|---|---|---|
| `delivery`, innings 1 | each first-innings delivery | `null` | `null` |
| `innings_break` | between the innings; carries `target` | `null` | `null` |
| `chase_start` | before the first chase ball (state 0) | features | model |
| `delivery`, innings 2, undecided | each chase delivery, wides and no-balls included | features after the delivery | model |
| `delivery`, innings 2, deciding | the delivery that decides the chase | the final state; `required_run_rate` is `null` | exactly 1.0 or 0.0, with `outcome` |

Field notes:
- `seq` numbers the timeline from 1.
- Deliveries keep Cricsheet's order. `over`, `ball_in_over` and `legal_ball_number` come from `ipl_core`,
  and no over is assumed to have six balls.
- A wide or no-ball has `legal_ball_number: null` and shares the `ball_in_over` of the next legal ball.
- `score` and `wickets` are the batting side's totals after the delivery. Retired hurt does not count
  as a wicket.
- `win_probability` is always P(chasing team wins).
- `event` is the display label from `ipl_core.labels.delivery_label`, provisional per revision 6. Its
  grammar is `W` / `<n>W`, `wd` / `<n>wd`, `nb` / `<n>nb`, runs off the bat, then `<n>b`, `<n>lb`,
  `<n>p` and `rh`, joined by `+`. Examples: `"nb+4b"`, `"2wd+5p"`, `"W+1"`, `"1lb+rh"`.
- `delivery` holds the structured delivery data (see "Additions to the contract" below).
- Every usable chase ends on its last recorded delivery, so the deciding delivery is the last entry.

#### The deciding delivery

The delivery that decides the chase is the last timeline entry. It carries everything a normal chase
delivery does:
- `score` and `wickets`;
- a complete `state` with `runs_remaining`, `balls_remaining`, `wickets_remaining` and
  `current_run_rate`. `required_run_rate` is `null`, because ipl_core defines no required rate once the
  chase is decided;
- `outcome`: `chase_won` or `chase_lost`;
- `win_probability`: exactly 1.0 or 0.0. It is never computed by the model, which only ever receives
  undecided states.

`runs_remaining` can be 0 or negative after a winning hit, and `balls_remaining` can be 0, as ipl_core
records them. Show `max(0, runs_remaining)` if a non-negative figure is wanted.

### Additions to the contract

These go beyond contract revision 5 and the revision 6 proposals, and need agreeing with the frontend:

| Addition | Where | Meaning |
|---|---|---|
| `delivery` object | every timeline `delivery` entry | Revision 6 structured data: `runs_batter`, `runs_extras`, `runs_total`, `extras`, `wickets` |
| `wickets` (integer) vs `delivery.wickets` (list) | timeline entry vs its `delivery` | The entry's `wickets` is the batting side's wicket count after the delivery. `delivery.wickets` lists every Cricsheet wicket entry on this one delivery. Revision 6 proposed the list on the entry itself; it is nested to avoid the name clash |
| `delivery.extras` | `delivery` | Every extras category on the delivery with its runs, e.g. `{"noballs": 1, "byes": 4}`; `{}` if none |
| `fielders` | each `delivery.wickets` item | `{kind, player_out, fielders}`: `fielders` lists the fielders' names, `[]` if none. Entries such as `retired hurt` are included but do not add to the integer `wickets` count |
| `outcome` | timeline `delivery` entries and `/api/predict` responses | `chase_won` or `chase_lost` once the chase is decided, else `null`. Always `null` in the first innings |
| `state` on the deciding delivery | last timeline entry | The final chase state; revision 5 had `state: null` there |
| Tie → 422 | `/api/predict` | A terminal request with level scores (`runs_remaining == 1` and no wickets or balls left) is a tie. Ties are excluded by the contract and their winner cannot be known from the features, so the API answers 422 instead of guessing |
| `required_run_rate` check | `/api/predict` | Required (non-null) for an undecided state. It must match `ipl_core`'s `runs_remaining × 6 / balls_remaining` within **0.01**, so values rounded to two decimals pass. Otherwise the answer is 422. It is ignored for terminal states, where `null` is expected |

### Fields for the frontend

| Display | Field |
|---|---|
| Score | `score` (runs) and `wickets` (integer count) on each timeline entry |
| Event label | `event`, display only; use `delivery` for logic |
| Win probability | `win_probability`: P(chasing team wins); `null` in the first innings and at the innings break |
| Result | `outcome` on the last entry: `chase_won` or `chase_lost` |
| Chase situation | `state` (runs, balls and wickets remaining; run rates) on `chase_start` and on every chase delivery |
| Over and ball | `over` (0-based) and `ball_in_over`, as in Cricsheet's `over.ball` |
| Legal balls bowled | `legal_ball_number`: the running count, `null` on wides and no-balls. In the chase, use `120 - state.balls_remaining` instead |

Errors use FastAPI's `{"detail": ...}` format:

| Status | When |
|---|---|
| 404 | `match not found`: unknown or non-replayable match |
| 404 | `replay not started`: `GET .../replay/state` before a start |
| 409 | `replay/next` before `start`, or after the replay has finished |
| 422 | A malformed match id, filter or predict request |
| 500 | `replay could not be built`: the model failed on a state |
| 503 | The model is not loaded |

## Step-by-step replay (additional, not in the contract)

These stateful endpoints predate the contract alignment and are kept for a frontend that wants the
server to hold the position. They use the same chase states and probabilities as the timeline.

| Method and path | Result |
|---|---|
| `POST /api/matches/{match_id}/replay/start` | Start or restart the chase replay; returns state 0 |
| `POST /api/matches/{match_id}/replay/next` | Advance one chase delivery; returns the new state |
| `GET /api/matches/{match_id}/replay/state` | The current state plus the probability history so far |

Each response carries:
- the score, wickets, overs and target;
- the runs, balls and wickets remaining, and both run rates;
- both teams, `win_probability`, `position`, `total_steps` and `completed`;
- the current delivery, including the full `wickets` list.

State is kept in process memory: one replay per match, shared by all clients of that process.

## Limitations

- **Step-by-step replays are per process.** With several replicas, use the stateless `GET .../replay`
  timeline, or sticky sessions.
- **No curated replay set yet.** `data/replay/` and its `index.json` from contract section 3 don't exist.
  The app serves every usable 2008–2025 match in `REPLAY_DATA_DIR`.
- **Provisional labels.** The `event` grammar and the structured delivery fields are revision 6
  proposals, still to be agreed.
- **Logging:** the app uses plain logging; the JSON log format for ELK (contract section 6) is not
  implemented. CORS is not configured, because the contract serves the frontend and API from one origin
  through nginx.

## Tests

```bash
pip install -r backend/requirements-dev.txt
pytest backend/tests
```

The tests run the app in-process with FastAPI's `TestClient`, so no server needs to be started. They use
the tracked fixtures in `data/fixtures/cricsheet` and the real bundle in `models/`.
