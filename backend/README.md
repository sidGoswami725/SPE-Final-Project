# backend

FastAPI service for the IPL Live Win Predictor (contract revision 5 section 4, with the revision 6
amendments). It lists historical IPL matches and serves each match's ball-by-ball timeline with the chasing
team's win probability from the champion model. It also predicts a single match state.

**Historical, not live.** Every match is historical Cricsheet data. Nothing here is a live feed. There are
two sections:

| | Historical Replay | Simulated Live |
|---|---|---|
| Endpoints | `/api/matches/...` | `/api/simulated-live/...` ([below](#simulated-live)) |
| Matches | usable 2008–2025 matches | the 70 usable 2026 matches |
| What a response shows | the whole match: result, target and complete timeline | only what has happened so far; one entry per advance |
| Session state | none, or per process (step-by-step replay) | none: a signed cursor travels with each request |
| `data_source` | `"historical"` | `"simulated_live"` |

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
| `LOG_FORMAT` | `json` | `json`: one JSON object per log line on stdout (for ELK); `text`: readable lines for local development ([Logging](#logging)) |
| `SIMULATED_LIVE_DATA_DIR` | unset: Simulated Live answers 503 | Cricsheet JSON files; the usable 2026 matches in it are served. Set it explicitly, e.g. `data/raw/ipl_json` |
| `SIMULATION_SECRET` | unset: Simulated Live answers 503 | HMAC-SHA256 key for session cursors. At least 32 characters, identical on every replica. A secret: never commit it |
| `SIMULATION_TTL_SECONDS` | `21600` (6 hours) | Session lifetime, fixed when the session starts (1 s to 7 days) |
| `SIMULATED_LIVE_DATASET_SHA256` | unset: not pinned | If set, Simulated Live refuses data with any other checksum |

`data/raw/` exists only on the training machine (see `data/README.md`). Elsewhere, point
`REPLAY_DATA_DIR` at a directory of Cricsheet files. For example, the tracked fixtures:
`REPLAY_DATA_DIR=data/fixtures/cricsheet`. In containers the contract's paths are `/app/models` and
`/app/data/replay`, so set both variables.

Served matches:
- Only matches that `ipl_core` marks usable are served. This excludes ties, no-results, DLS and
  reduced-overs matches, and incomplete records.
- Historical Replay serves seasons 2008–2025 only. The 2026 season is never served there; it is the
  Simulated Live season.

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
| Overs (`"12.0"`) | `overs` on match innings, replay steps and Simulated Live scoreboards: read from the latest delivery's `over` and `ball_in_over`. An over is complete after its sixth legal ball |

**Overs and irregular overs.** Umpires occasionally allowed a 7-ball over or stopped at 5 balls; seven served
matches have one (7 balls: 335994, 392198, 419155, 1136564; 5 balls: 335987, 336015, 501202; none in 2026).
Labels stay as recorded (`10.7` is the seventh ball), and so do `legal_balls`, `legal_ball_number`,
`balls_remaining` and every model feature. Only the `overs` strings are derived from the delivery's position,
so the match overview, Historical Replay and Simulated Live agree: 335994's chase reads `12.0` after
73 legal balls (dividing legal balls by six gave `12.1`).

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

## Simulated Live

A 2026 match as if it were happening now: each `advance` reveals the next delivery, and nothing after the
current position is ever sent. The 2026 season was evaluated once in M8.2 and is the demonstration set
(`ml/reports/m8-holdout-report.md`); the champion is used unchanged.

| Method and path | Request | Result |
|---|---|---|
| `GET /api/simulated-live/matches` | – | The 70 usable 2026 matches, oldest first, pre-match facts only |
| `POST /api/simulated-live/{id}/start` | – | A new session at position 0 (nothing revealed) and its cursor |
| `POST /api/simulated-live/{id}/advance` | `{"cursor": "<cursor>"}` | The next single entry and a new cursor |
| `GET /api/simulated-live/{id}/state?cursor=<cursor>` | – | Every entry revealed so far (for a page reload) |

The code: `app/simulation.py` (what is known at a position; no HTTP), `app/cursor.py` (signing),
`app/schemas_live.py` (strict response models) and `app/simulated_live.py` (the router). Parsing, chase
states, features, labels and prediction come from `ipl_core` and the loaded bundle, as in Historical Replay.

### A session

Positions count revealed entries. Entries have the historical timeline's shapes (`delivery`,
`innings_break`, `chase_start`), and once a match is finished its entries equal its Historical Replay
timeline exactly:

| Position | `status` | Entry | `target` | `win_probability` |
|---|---|---|---|---|
| 0 | `pre_match` | none | `null` | `null` |
| 1 … n1 | `first_innings` | first-innings delivery | `null` | `null` |
| n1 + 1 | `innings_break` | `innings_break` with the target | revealed | `null` |
| n1 + 2 | `chase` | `chase_start`: state 0 | target | model |
| later | `chase` | chase delivery with its state | target | model |
| last | `finished` | the deciding delivery, with `outcome` | target | exactly 1.0 or 0.0 |

```jsonc
GET /api/simulated-live/matches
{"data_source": "simulated_live", "count": 70, "model_version": "20261205-lr-3c091d5c8cc8",
 "dataset_checksum": "sha256:f542bfd6ad0e59168073701f66344e38299645d4c778a4116f9bc6f2c212cc59",
 "matches": [{"match_id": "1527674", "date": "2026-03-28", "season": 2026,
              "venue": "M Chinnaswamy Stadium, Bengaluru", "city": "Bengaluru",
              "teams": ["Royal Challengers Bengaluru", "Sunrisers Hyderabad"]}, ...]}

POST /api/simulated-live/1527674/start
{"session_id": "893fc767f575e2de1f6e888079c37770", "match_id": "1527674", "data_source": "simulated_live",
 "model_version": "20261205-lr-3c091d5c8cc8", "teams": ["Royal Challengers Bengaluru", "Sunrisers Hyderabad"],
 "position": 0, "status": "pre_match", "cursor": "v1.eyJkcyI6I…", "expires_at": "2026-12-07T10:18:49Z",
 "scoreboard": null, "first_innings": null, "target": null, "win_probability": null,
 "probability_source": null, "result": null, "entry": null}

POST /api/simulated-live/1527674/advance   {"cursor": "v1.eyJkcyI6I…"}
{..., "position": 1, "status": "first_innings", "cursor": "v1.…",
 "scoreboard": {"innings": 1, "batting_team": "Sunrisers Hyderabad", "bowling_team": "Royal Challengers Bengaluru",
                "runs": 0, "wickets": 0, "legal_balls": 1, "overs": "0.1"},
 "first_innings": null, "target": null, "win_probability": null, "probability_source": null, "result": null,
 "entry": {"seq": 1, "kind": "delivery", "innings": 1, "over": 0, "ball_in_over": 1, "legal_ball_number": 1,
           "batting_team": "Sunrisers Hyderabad", "event": "0", "batter": "TM Head", "bowler": "JA Duffy",
           "score": 0, "wickets": 0, "state": null, "win_probability": null, "outcome": null,
           "delivery": {"runs_batter": 0, "runs_extras": 0, "runs_total": 0, "extras": {}, "wickets": []}}}

// position 125: the innings break reveals the target
{..., "position": 125, "status": "innings_break", "target": 202,
 "first_innings": {"innings": 1, "batting_team": "Sunrisers Hyderabad", ..., "runs": 201, "wickets": 9, "overs": "20.0"},
 "entry": {"seq": 125, "kind": "innings_break", "innings": null, "target": 202, "state": null, "win_probability": null}}

// position 126: the chase starts; the first model prediction
{..., "position": 126, "status": "chase", "win_probability": 0.24358801306074887, "probability_source": "model",
 "entry": {"seq": 126, "kind": "chase_start", "innings": 2, "score": 0, "wickets": 0,
           "state": {"runs_remaining": 202, "balls_remaining": 120, "wickets_remaining": 10,
                     "current_run_rate": 0.0, "required_run_rate": 10.1},
           "win_probability": 0.24358801306074887}}

// position 227: the deciding delivery; the result appears only now
{..., "position": 227, "status": "finished", "win_probability": 1.0, "probability_source": "terminal",
 "result": {"outcome": "chase_won", "winner": "Royal Challengers Bengaluru", "win_by": {"wickets": 6}},
 "entry": {"seq": 227, "kind": "delivery", "innings": 2, "over": 15, "ball_in_over": 4, "event": "4",
           "score": 203, "wickets": 4, "state": {"runs_remaining": -1, "balls_remaining": 26, ...,
           "required_run_rate": null}, "win_probability": 1.0, "outcome": "chase_won", ...}}

POST /api/simulated-live/1527674/advance   {"cursor": "<the position-227 cursor>"}
409 {"detail": "simulation finished; start a new session"}
```

`GET .../state?cursor=…` returns the same session fields as the response that issued the cursor, with
`entries` (every revealed entry, in order) instead of `entry`.

### The cursor

```
v1.<payload>.<signature>
payload   = base64url(JSON {"ds": dataset checksum, "exp": expiry (Unix s), "mid": match id,
                            "mv": model version, "pos": position, "sid": session id})   (sorted keys, compact)
signature = base64url(HMAC-SHA256(SIMULATION_SECRET, "v1." + payload))
```

- **Stateless.** The server keeps nothing between requests: no Redis, no session registry, no sticky
  sessions. Any replica with the same `SIMULATION_SECRET`, model and data can serve any request.
- **Deterministic.** Each response is a pure function of the match, the position and the model. The
  expiry is fixed when the session starts and copied forward, so the same cursor always gives the same
  response and the same next cursor. A retried `advance` never advances twice; a client should ignore a
  response whose position is not its own position + 1.
- **Verified before use.** The signature is checked in constant time before anything in the payload is
  trusted. The payload is readable by the client and holds nothing about the rest of the match.
- **Dataset checksum.** `sha256:` + SHA-256 over the sorted lines `<file name> <file sha256>\n` of the
  served 2026 files (the method of `data/manifest.yaml`). For the snapshot in `data/manifest.yaml` it is
  `sha256:f542bfd6…c212cc59` (above). Pin it with `SIMULATED_LIVE_DATASET_SHA256` so a replica with
  different files refuses to start Simulated Live instead of breaking sessions.

### Errors

| Status | When |
|---|---|
| 400 | A malformed or tampered cursor, one signed with another secret, or a cursor for a different match |
| 404 | `match not found in the simulated-live set`: unknown, excluded or not a 2026 match |
| 409 | The model version or the dataset checksum differs from the one the session started with (e.g. during a rolling update): start a new session |
| 409 | `advance` on a finished simulation |
| 410 | The session has expired |
| 422 | A malformed match id, a missing cursor, or extra fields in the request body |
| 503 | Simulated Live is not configured (no or short `SIMULATION_SECRET`, no data directory, bad TTL, checksum mismatch), its data could not be loaded, or the model is not loaded. Configuration problems are named in the detail; data-loading failures say only `simulated-live data could not be loaded (see server log)`, and the traceback and paths go to the server log. The secret is never shown |

A configuration problem disables only Simulated Live: Historical Replay and `/health` are unaffected, and
the reason is logged at startup (`simulated_live_unavailable: ...`).

### No future data

- **Built from the revealed match only.** Every response comes from a copy of the match cut after the
  current entry (`simulation.revealed_view`). The winner, margin and super overs are blanked until the
  revealed chase is decided. In the first innings the chasing innings and the target are absent from it.
  Future deliveries never reach a score, a feature or a prediction.
- **Predictions.** None in the first innings or at the break. From the chase start, each `advance` calls
  `Bundle.predict_proba` once, on the current state from `ipl_core.states.match_states` of the revealed
  match. The deciding delivery gets exactly 1.0 or 0.0, with no model call.
- **Strict response models** (`extra="forbid"`) list every field. Never sent: the winner, result or margin
  before the end; the target before the break; future deliveries; and any total length (entries,
  deliveries or overs to come). The match list has no winner, margin, result, toss or target, and sorts
  the teams alphabetically so that it does not show who batted first.
- **No skipping ahead.** A client can only reach position n + 1 from a valid signed cursor for position n.
- **Tested by comparison.** For every position of each test match, the frame equals the frame computed
  from a copy whose future is replaced by a fake winner, margin and target and no later deliveries.

What it cannot hide: the 2026 results are public, so this controls what the API reveals, not secrecy.
Being in the list shows that a match was not a tie, no-result or DLS game. A batter recorded as absent hurt
for the whole chase is known to the chase rules from the start, as in Cricsheet; it affects the state only
when the innings needs that batter (contract amendment A8).

### Running it locally

```bash
export SIMULATED_LIVE_DATA_DIR=data/raw/ipl_json          # needs the training machine's raw data
export SIMULATION_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
uvicorn app.main:app --app-dir backend --reload
curl -s localhost:8000/api/simulated-live/matches | head -c 400
C=$(curl -s -X POST localhost:8000/api/simulated-live/1527674/start | python -c 'import json,sys; print(json.load(sys.stdin)["cursor"])')
curl -s -X POST localhost:8000/api/simulated-live/1527674/advance -H 'content-type: application/json' -d "{\"cursor\": \"$C\"}"
```

With several local processes or replicas, give all of them the same `SIMULATION_SECRET`. In Kubernetes,
put it in a Secret (or Vault) and mount the same 2026 files and model in every pod.

## Logging

Every log line, the app's and uvicorn's, is one JSON object on stdout (`LOG_FORMAT=json`, the default;
`LOG_FORMAT=text` gives readable lines for local development). Format and field names: contract section 6
(`docs/contracts.md`); implementation: `app/observability.py`.

| `event` | When |
|---|---|
| `http_request` | Every request: `method`, `route` (template), `path`, `status`, `latency_ms` (whole request), `request_id`, `model_version`. Successful `/health` and `/version` (Kubernetes probes) are not logged; failing ones are |
| `prediction` | `POST /api/predict` and each Simulated Live `start` / `advance` / `state`: `prediction_type`, `match_id`, `teams`, `venue`, `win_probability`, `model_version`, `latency_ms` (model work), `request_id` |
| `replay_served` | A whole replay computed in one request (`GET .../replay`, `POST .../replay/start`): one event with `n_timeline_entries`, not one per ball |
| `model_loaded` | Startup: `model_version`, `feature_version`. Also `matches_loaded`, `simulated_live_loaded`, `simulated_live_unavailable`, `startup_error` |

Never logged: query strings (the Simulated Live cursor of `GET .../state`), request and response bodies
(the cursor of `POST .../advance`), headers, the session id, secrets. uvicorn's own access log is switched off
because it would log query strings. `path` is logged only when the request matched a route. Team and venue
names sent to `POST /api/predict` are free text: logged only if they are names of the loaded matches,
otherwise as `"other"`. `request_id` is Nginx's `X-Request-ID` (if it looks like an id) or a new UUID; it
links the `http_request` and `prediction` lines of one request.

## Limitations

- **Step-by-step replays are per process.** With several replicas, use the stateless `GET .../replay`
  timeline, or sticky sessions. (Simulated Live has no such limit: its sessions are cursors.)
- **Simulated Live pacing is the client's.** A client may call `advance` as fast as it likes; it never
  sees more than it advanced to. Rate-limit at the ingress if needed.
- **Simulated Live is not in `/health`.** A missing secret or data directory disables only Simulated Live,
  so readiness stays green for Historical Replay. Check the startup log or `GET /api/simulated-live/matches`
  (503 with the reason).
- **A corrupt match file disables Simulated Live.** If any numeric `<id>.json` in `SIMULATED_LIVE_DATA_DIR`
  cannot be read, Simulated Live refuses to start rather than serve an incomplete season. The season of an
  unreadable file is unknown, so when the directory is shared with Historical Replay a corrupt file of any
  season disables Simulated Live (Historical Replay skips that file, as before). Files with non-numeric names
  cannot be requested and are skipped with a warning.
- **The data is parsed twice at startup** when both sections read the same directory (about 2 s each with
  the full snapshot).
- **No curated replay set yet.** `data/replay/` and its `index.json` from contract section 3 don't exist.
  The app serves every usable 2008–2025 match in `REPLAY_DATA_DIR`.
- **Provisional labels.** The `event` grammar and the structured delivery fields are revision 6
  proposals, still to be agreed.
- **No drift score in the logs.** Model drift is not measured yet (a possible later extension).
- **CORS is not configured**, because the contract serves the frontend and API from one origin through nginx.

## Tests

```bash
pip install -r backend/requirements-dev.txt
pytest backend/tests
```

The tests run the app in-process with FastAPI's `TestClient`, so no server needs to be started. They use
the tracked fixtures in `data/fixtures/cricsheet` and the real bundle in `models/`.

`test_overs.py` covers the overs notation: ordinary overs, wides and no-balls (including the first ball of an
over), byes and leg-byes, the end of an innings, and the three fixtures with a 7-ball or 5-ball over. It also
checks that the overview, replay steps and Simulated Live scoreboards agree, and that labels and legal-ball
counts stay as recorded.

Simulated Live tests (`test_simulated_live.py`, `test_cursor.py`) re-date a few fixtures to 2026 in a
temporary directory, so they do not need the gitignored 2026 files. One test runs on the real 2026 season
(70 matches, the four M8.2 exclusions absent, the checksum above) and is skipped where `data/raw/` is
missing.
