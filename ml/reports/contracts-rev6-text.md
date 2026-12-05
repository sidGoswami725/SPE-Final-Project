# `docs/contracts.md` revision 6: exact replacement text

**Proposal; not yet applied.** Rationale and tests: `m2-contract-amendments.md`. Apply in the shared
documentation PR as follows:

1. Replace the status line at the top with block **R1**.
2. Replace the whole of section 1 ("`ipl_core` package") with block **R2**.
3. In section 4, replace the `event` bullet under the replay example with block **R3**.
4. In section 2, in the `metadata.json` example, replace the line `"feature_version": 1,` with block **R4**.
5. In section 4, replace the paragraph under `POST /api/predict` with block **R5** (only the version changes).

Sections 0, 3, 5, 6 and 7 are unchanged. Sections 2 and 4 change only as in R3–R5.

---

## R1. Status line

**Status: DRAFT for review (revision 6).** Agreed contracts let ML, backend/frontend and DevOps work
proceed in parallel. Change this file only by pull request, reviewed by both of us; bump the version
noted in the affected section.

Revision 6 (from ML milestone M2) changes section 1 and the replay label in section 4:
- typed parse results (`Match`, `Innings`, `Delivery`);
- all extras kept on each delivery;
- delivery numbering with no fixed six legal balls per over;
- name tables;
- all exclusion reasons kept;
- effective wickets for absent-hurt batters;
- a terminal state at 120 legal balls, with an outcome-consistency check.

**Feature version 2** (decided 2026-12-03): `wickets_remaining` is now 10 − effective wickets lost, so
absent-hurt batters count once the innings needs them. Feature names, their order, the other
definitions, the splits and the bundle format are unchanged. With Cricsheet data every non-terminal
state has the same value as under version 1. No bundle existed before this change, so nothing needs
migrating; `load_bundle()` refuses any bundle whose `feature_version` is not 2.

---

## R2. Section 1

## 1. `ipl_core` package (feature version 2)

One shared package used by **training, the backend and the quality gate**, so match states and features
are computed identically everywhere (proposal requirement).

- Layout: `ipl_core/pyproject.toml`, code in `ipl_core/ipl_core/`.
- Development install: `pip install -e ./ipl_core`. The backend image installs it with
  `pip install ./ipl_core` (the Docker build context becomes the repository root).

### Public API

```python
from ipl_core import FEATURE_VERSION, FEATURE_COLUMNS
from ipl_core.parse import parse_match, load_match  # Cricsheet JSON -> Match
from ipl_core.states import match_states            # Match -> list[MatchState]  (2nd innings only)
from ipl_core.model import load_bundle              # models/<version>/ -> Bundle
from ipl_core.labels import delivery_label          # Delivery -> replay "event" label (provisional, section 4)

match = load_match("data/replay/<match_id>.json")   # or: parse_match(cricsheet_dict, match_id="<id>")
if match.excluded_reason is None:
    states = match_states(match)
    bundle = load_bundle("models/<version>")
    model_states = [s for s in states if not s.is_terminal]
    probs = bundle.predict_proba([s.features() for s in model_states])  # P(chasing team wins)
```

- `parse_match(data, match_id) -> Match`: `data` is one Cricsheet JSON document (format 1.x) as a dict.
  `match_id` is required because a Cricsheet file does not contain its own id; the id is the file name.
- `load_match(path) -> Match` reads one file and uses its name without `.json` as the match id.
- Invalid match-level metadata raises `CricsheetFormatError`. That covers missing dates, venue, season,
  outcome or innings, a match without exactly two teams, and a Cricsheet format other than 1.x.
- A delivery that cannot be parsed never raises. It makes the match `incomplete_data` and is described in
  `Match.problems`.

### Parsed match

All parsed objects are immutable.

**`Match`** fields:
- `match_id`, `data_version`
- `season`, `season_label`: Cricsheet's raw label, e.g. `"2007/08"`
- `dates`; `date` is the first of them
- `venue`, `venue_raw`, `city`
- `teams`, `teams_raw`
- `toss`: `winner`, `decision`
- `result_type`: `"win"`, `"tie"` or `"no_result"`
- `winner`, `win_by`, `method`, `eliminator`
- `scheduled_overs`, `target`, `target_overs`
- `excluded_reasons`, `excluded_reason`, `problems`, `warnings`
- `innings`: the regular innings; `super_overs`: the super-over innings
- derived: `deliveries` (both regular innings, in order), `chasing_team`, `defending_team`

Notes on `Match`:
- `excluded_reasons` lists **every** matching exclusion rule, in the order of the "Exclusion rules"
  table. `excluded_reason` is the first of them (the primary reason), or `None` if the match is usable.
- `problems` explains `incomplete_data` and `outcome_disagreement`.
- `warnings` lists irregularities that do not exclude a match: miscounted overs, more than 120 legal
  balls in an innings, absent-hurt batters, and numbering disagreements.

**`Innings`** fields:
- `number`: 1 or 2 for regular innings; super overs are 3, 4, …
- `batting_team`, `bowling_team` (both standardised), `batting_team_raw`
- `is_super_over`
- `target_runs`, `target_overs`: Cricsheet `target`, chasing innings only
- `absent_hurt`
- `miscounted_overs`: over → balls bowled, from Cricsheet
- `deliveries`

Derived values:
- `runs`
- `wickets_fallen`: recorded dismissals, never adjusted
- `legal_balls`: recorded, never clamped
- `all_out_at` = 10 − number of absent-hurt batters. This is the eventual threshold; it never changes
  earlier states.

**`Delivery`** fields:
- `innings`: 1 or 2; super-over innings are 3, 4, …
- `seq`: 1-based position within its innings
- `over`: 0-based, Cricsheet's over number
- `ball_in_over`, `legal_ball_number`: see "Innings and legal balls"
- `actual_delivery`: Cricsheet's `"<over>.<ball>"`, unchanged
- `batting_team`, `bowling_team`, `batter`, `non_striker`, `bowler`
- `runs_batter`, `runs_extras`, `runs_total`, `extras`, `wickets`
- derived: `is_legal`, `is_wide`, `is_no_ball`, `dismissals`, `is_wicket`, `wicket_kind`, `player_out`

Notes on `Delivery`:
- `extras` holds every extras category on the delivery with its runs, exactly as Cricsheet records it
  (`wides`, `noballs`, `byes`, `legbyes`, `penalty`), for example `{"noballs": 1, "byes": 4}`. It is `{}`
  when there are none. `runs_extras` is their sum. There is no single extras type.
- `is_legal` is false if `extras` contains `wides` or `noballs`, whatever else it contains.
- `wickets` holds every wicket entry (`kind`, `player_out`, `fielders`), including non-dismissals
  (`retired hurt`, `retired not out`).
- `dismissals` counts the entries that are wickets, and `is_wicket` is `dismissals > 0`.
- `wicket_kind` and `player_out` describe the first dismissal, and are `None` when there is none.

**`MatchState`** carries:
- the features below
- `match_id`
- `state_index` (0 = before the first ball)
- `delivery_seq`: the `seq` of the chase delivery it follows; `None` for state 0
- `target`, `runs`, `legal_balls_bowled`, `wickets_fallen`, `declared_unavailable`,
  `effective_wickets_lost`
- `is_terminal`
- `outcome`: `chase_won`, `chase_lost`, or `None` while undecided
- `label`: 1 if the chasing team won the match, 0 if not

### Innings and legal balls

- A full innings is **20 overs = 120 legal balls**. An over normally ends after 6 legal balls. The data
  also contains umpire-miscounted overs of 5 or 7 legal balls (Cricsheet `miscounted_overs`). Nothing
  assumes six legal balls per over, and such matches are not excluded.
- **Legal ball:** any delivery that is not a wide or a no-ball. Byes, leg-byes and penalty-only
  deliveries are legal.
- `ball_in_over` = legal balls already bowled in the over + 1, derived from delivery order. A wide or
  no-ball therefore shares the number of the next legal ball, and the value can be 7 in a miscounted over.
- `legal_ball_number` = running count of legal balls in the innings (`None` for wides and no-balls).
  It is **never clamped** and can exceed 120 after a 7-ball over; one first innings in the current
  snapshot has 121.
- The derived `<over>.<ball_in_over>` is checked against Cricsheet's `actual_delivery`. A disagreement is
  recorded in `Match.warnings` and does **not** exclude the match.
- An innings can **end early for normal reasons**: the chasing side reaches the target, or the side is
  all out (see "Wickets and absent-hurt batters"). That is not a reduced-overs match (see "Exclusion
  rules").

### When states are generated

- One **initial state** (`state_index = 0`) before the first ball of the second innings
  (`runs_remaining = target`, `balls_remaining = 120`, `wickets_remaining = 10`). It is non-terminal and
  its label is valid, so it is **included in training and evaluation** like every other non-terminal state.
- Then one state **after every delivery event** in the second innings, **including wides and no-balls**.
  After an illegal delivery `balls_remaining` is unchanged, while `runs_remaining` (and possibly
  `wickets_remaining`, e.g. a run-out off a no-ball) can change.
- States stop at the **first terminal state**. Any chase deliveries recorded after it are counted,
  reported as a warning and never turned into states.
- First-innings deliveries never produce `MatchState`s (the model covers chases only). They appear in
  replay as events without a prediction (section 4).

### Wickets and absent-hurt batters

- `wickets_fallen`: recorded dismissals so far in the chase. `retired hurt` and `retired not out` are
  excluded; `retired out` counts. It is never adjusted.
- `declared_unavailable`: the number of absent-hurt batters treated as unavailable at this state.
  - **Cricsheet gives no timestamp for absent-hurt unavailability.** It lists absent-hurt batters for the
    whole innings. The point at which they count is therefore an **inference** made from this dataset:
    the delivery on which the innings needs a batter who is unavailable.
  - With *k* absent-hurt batters, that is the first delivery after which `wickets_fallen >= 10 − k`.
    `declared_unavailable` is 0 before that delivery and *k* from it onwards.
  - The inference determines the effective terminal point only. **Earlier states are never affected** by
    an absent-hurt entry.
- `effective_wickets_lost = wickets_fallen + declared_unavailable`.
- `wickets_remaining = 10 − effective_wickets_lost`. This is the model feature.
- With Cricsheet data the inferred point always ends the chase, so every non-terminal state has
  `declared_unavailable = 0`.

### Terminal states

A state is **terminal** at the first point where the chase is decided. Conditions are checked in this
order:

| Condition | `outcome` |
|---|---|
| `runs_remaining <= 0` (target reached; this includes the 120th legal ball) | `chase_won` |
| `wickets_remaining == 0` (effective wickets lost reach 10) with `runs_remaining > 0` | `chase_lost` |
| `legal_balls_bowled >= 120` with `runs_remaining > 0` | `chase_lost` |

- `balls_remaining = 120 − legal_balls_bowled`. The recorded legal-ball count is **never clamped**: 120
  only decides when the chase is over.
- Terminal states are **excluded from training and evaluation** and are **never passed to the model**.
  Their displayed probability is 1.0 (`chase_won`) or 0.0 (`chase_lost`).
- `required_run_rate` is defined only when `balls_remaining > 0`; for terminal states it is `None`.
  Every non-terminal state has `balls_remaining >= 1`, so no division by zero can reach the model.
- `current_run_rate` is 0.0 while `legal_balls_bowled == 0` (state 0, or wides/no-balls before the first
  legal ball).
- A level score after the final ball (`runs_remaining == 1`) is a tie. Tied matches are excluded, so this
  case never appears in usable data.
- **Outcome consistency.** The terminal outcome must agree with the recorded winner (`chase_won` exactly
  when the chasing team won). A match where it does not is excluded as `outcome_disagreement` (see
  "Exclusion rules"). It is never given a contradictory label.

### Cricket rules (covered by tests with real Cricsheet fixtures)

| Rule | Decision |
|---|---|
| Runs | Team runs include all extras (wides, no-balls, byes, leg-byes, penalty runs). |
| Wickets | See "Wickets and absent-hurt batters". |
| Target | Cricsheet `innings[1].target.runs` when present, otherwise first-innings total + 1. |
| Super overs | Super-over innings are parsed into `Match.super_overs` and ignored for states. |
| Team names | Renamed franchises map to their current name: Delhi Daredevils → Delhi Capitals; Kings XI Punjab → Punjab Kings; Royal Challengers Bangalore → Royal Challengers Bengaluru; Rising Pune Supergiants → Rising Pune Supergiant. Different franchises are never merged: Deccan Chargers ≠ Sunrisers Hyderabad, Gujarat Lions ≠ Gujarat Titans; Pune Warriors and Kochi Tuskers Kerala are kept as they are. |
| Venue names | Spelling and city variants and renamed grounds map to the ground's current Cricsheet name: Feroz Shah Kotla, Delhi → Arun Jaitley Stadium; Sardar Patel Stadium, Motera, Ahmedabad → Narendra Modi Stadium, Ahmedabad; Punjab Cricket Association Stadium, Mohali, Chandigarh → Punjab Cricket Association IS Bindra Stadium, Mohali, Chandigarh; Subrata Roy Sahara Stadium, Pune → Maharashtra Cricket Association Stadium, Pune; M Chinnaswamy Stadium, Bangalore → M Chinnaswamy Stadium, Bengaluru. Mullanpur (Maharaja Yadavindra Singh International Cricket Stadium, New Chandigarh) is a different ground and stays separate. |
| Unknown names | Teams and venues not in these tables keep their raw names. The tables live in `ipl_core/names.py` and are tested. |
| Season | Integer year of the match date (Cricsheet's `2020/21` becomes 2020). |

### Exclusion rules

Decided from **match metadata**, never from how many balls an innings lasted. Every matching rule is
recorded in `excluded_reasons`; the first one in this table's order is the primary reason
(`excluded_reason`).

| `excluded_reason` | Cricsheet evidence |
|---|---|
| `no_result` | `info.outcome.result == "no result"` (includes abandoned matches) |
| `tie` | `info.outcome.result == "tie"` (decided by super over or otherwise) |
| `dls_or_revised_target` | `info.outcome.method` present (e.g. `D/L`, `DLS`, `VJD`) |
| `reduced_overs` | `info.overs` present and less than 20, **or** `innings[1].target.overs` present and less than 20 |
| `incomplete_data` | fewer than two regular innings, or a delivery that cannot be parsed |
| `outcome_disagreement` | checked only when no rule above applies: the chase's terminal outcome (see "Terminal states") contradicts `info.outcome.winner`, for example a target reached only after 120 legal balls |

- An innings that ends early because the target was reached or the side was all out is **not** excluded.
- If `info.overs` is missing, the match is treated as a standard 20-over match unless another rule
  applies.
- A chase that ends **without** a terminal state is not an `outcome_disagreement`; it is reported as a
  warning (an open case, see the M2 amendment notes).
- Excluded matches, including `outcome_disagreement`, stay fully parsed for audit and inspection. They
  never produce training or evaluation states and are not replayable.
- Excluded matches are counted by primary reason in each dataset manifest.

### Match state features

| Feature | Type | Definition |
|---|---|---|
| `runs_remaining` | int | target − 2nd-innings runs so far |
| `balls_remaining` | int | 120 − legal balls bowled in the 2nd innings |
| `wickets_remaining` | int | 10 − effective wickets lost (see "Wickets and absent-hurt batters") |
| `current_run_rate` | float | runs / (legal balls bowled / 6); 0.0 when no legal ball has been bowled |
| `required_run_rate` | float | runs_remaining / (balls_remaining / 6); non-terminal states only |
| `batting_team` | str | standardised chasing team |
| `bowling_team` | str | standardised defending team |
| `venue` | str | standardised venue |
| `season` | int | year |

`FEATURE_COLUMNS` lists exactly these nine names in this order. `target` is **not** a model feature;
it is kept on every `MatchState` and in the API as match metadata. `FEATURE_VERSION` is 2: version 1
(revision 5) defined `wickets_remaining` as 10 − wickets fallen.

**Training and evaluation use every non-terminal state**, including the initial chase state, and no
terminal state.

### Data splits (by match date, never by delivery)

*(unchanged from revision 5)*

### Metrics

*(unchanged from revision 5)*

---

## R3. Section 4, replay `event` (provisional)

- `event` is a short display label from `ipl_core.labels.delivery_label(delivery)`. Tokens are joined by
  `+` in this order, each only when it applies:
  - `W` (or `<n>W`): dismissals
  - `wd` / `<n>wd`: Cricsheet's wides runs
  - `nb` / `<n>nb`: no-ball runs
  - runs off the bat
  - `<n>b`, `<n>lb`, `<n>p`: byes, leg-byes, penalty runs
  - `rh`: a retired-hurt / retired-not-out entry

  A delivery with nothing else is `"0"`. Examples: `"4"`, `"W"`, `"W+1"`, `"wd"`, `"5wd"`, `"nb+4"`,
  `"nb+4b"`, `"1lb"`, `"2wd+5p"`, `"rh"`.
- *Proposed, to agree with the backend:* each delivery entry also carries the structured delivery data
  next to the label, so the label is for display only. That data is `runs_batter`, `runs_extras`,
  `runs_total`, `extras` (category → runs) and `wickets` (list of `{kind, player_out}`).
- **Provisional:** the label grammar, the structured fields and the module path are frozen only after
  the backend developer agrees.

---

## R4. Section 2, `metadata.json` example

```json
  "feature_version": 2,
```

---

## R5. Section 4, `POST /api/predict` response

Request: the `FEATURE_COLUMNS` values. Response:
`{"win_probability": "<float>", "model_version": "<bundle version>", "feature_version": 2}`. Invalid
input → `422` (FastAPI validation format). A terminal state (e.g. `balls_remaining == 0` or
`runs_remaining <= 0`) is answered with 1.0/0.0 and `"terminal": true`, without calling the model.
