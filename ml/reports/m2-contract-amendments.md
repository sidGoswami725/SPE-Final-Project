# Proposed amendments to `docs/contracts.md` (from M2)

**Status: approved by Siddharth (2026-12-02); A9 provisional pending the backend developer. Not yet
applied to `docs/contracts.md`.**

The exact, consolidated revision 6 text, ready to paste, is in
[`contracts-rev6-text.md`](contracts-rev6-text.md). This file records each amendment, its rationale and
its tests.

| Amendment | Subject | Status |
|---|---|---|
| A1–A6 | Parser interface, deliveries, numbering, `Innings`/`Match`, name tables | Approved |
| A7 | Effective wickets and absent-hurt batters (dataset-specific inference) | Approved |
| A8 | Terminal state at 120 legal balls, plus the outcome-consistency safeguard | Approved |
| A9 | Replay delivery labels, plus structured delivery data | **Provisionally approved**; to agree with the backend developer |
| A10 | Unresolved edge cases | Approved as documentation; no rule proposed |

The only change to the exclusion rules is the **new `outcome_disagreement` reason** (A8 safeguard),
which is checked last. The nine features, their order, the splits and the bundle format are unchanged.
`wickets_remaining` is redefined as 10 − effective wickets lost (A7). It has the same value as before on
every non-terminal state in the data. **Decided 2026-12-03: the feature version is bumped to 2** anyway,
to mark the changed definition; no bundle existed yet. The revision 6 text (blocks R1, R2, R4, R5) carries
the bump.

**Code and tests.**
- `ipl_core/chase.py` implements A7 and A8. It is internal; M3 builds `MatchState` on it.
- `ipl_core/parse.py` applies the `outcome_disagreement` check.
- `ipl_core/labels.py` implements A9 and stays provisional.
- Tests: `ipl_core/tests/test_chase_rules.py`, `test_labels.py` and `test_snapshot.py`.
- M3 (`ipl_core/states.py`, `features.py`, `splits.py`) builds on these; see `ml/reports/dataset-report.md`.

---

## A1. Parsing entry points

*Replace the first lines of the "Public API" code block in section 1, and add this text after it:*

> ```python
> from ipl_core.parse import parse_match, load_match   # Cricsheet JSON -> Match
>
> match = load_match("data/replay/<match_id>.json")    # or: parse_match(cricsheet_dict, match_id="<id>")
> ```
>
> - `parse_match(data, match_id) -> Match`: `data` is one Cricsheet JSON document (format 1.x) as a dict.
>   `match_id` is required because a Cricsheet file does not contain its own id; the id is the file name.
> - `load_match(path) -> Match` reads one file and uses its name without `.json` as the match id.
> - Invalid match-level metadata raises `CricsheetFormatError`. That covers missing dates, venue, season,
>   outcome or innings, a match without exactly two teams, and a Cricsheet format other than 1.x.
> - A delivery that cannot be parsed never raises. It makes the match `incomplete_data` and is described
>   in `Match.problems`.

## A2–A3. `Delivery`

*Replace the `Delivery` bullet in section 1 with:*

> - `Delivery` fields:
>   - `innings`: 1 or 2; super-over innings are 3, 4, …
>   - `seq`: 1-based position of the delivery within its innings
>   - `over`: 0-based, Cricsheet's over number
>   - `ball_in_over`, `legal_ball_number`: see "Innings and legal balls"
>   - `actual_delivery`: Cricsheet's `"<over>.<ball>"`, unchanged
>   - `batting_team`, `bowling_team`, `batter`, `non_striker`, `bowler`
>   - `runs_batter`, `runs_extras`, `runs_total`, `extras`, `wickets`
>   - derived: `is_legal`, `is_wide`, `is_no_ball`, `dismissals`, `is_wicket`, `wicket_kind`, `player_out`
>
>   Details:
>   - `extras` holds every extras category on the delivery with its runs, exactly as Cricsheet records it
>     (`wides`, `noballs`, `byes`, `legbyes`, `penalty`), for example `{"noballs": 1, "byes": 4}`. It is
>     `{}` when there are none. `runs_extras` is their sum. There is **no** single `extras_type`.
>   - `is_legal` is false if `extras` contains `wides` or `noballs`, whatever else it contains.
>   - `wickets` holds every wicket entry (`kind`, `player_out`, `fielders`), including non-dismissals
>     (`retired hurt`, `retired not out`).
>   - `dismissals` counts the entries that are wickets, and `is_wicket` is `dismissals > 0`.
>   - `wicket_kind` and `player_out` describe the first dismissal, and are `None` when there is none.

## A4. Delivery numbering

*Replace the bullets of "Innings and legal balls" in section 1 with:*

> - A full innings is **20 overs = 120 legal balls**. An over normally ends after 6 legal balls. The data
>   also contains umpire-miscounted overs of 5 or 7 legal balls (Cricsheet `miscounted_overs`). Nothing
>   assumes six legal balls per over, and such matches are not excluded.
> - **Legal ball:** any delivery that is not a wide or a no-ball. Byes, leg-byes and penalty-only
>   deliveries are legal.
> - `ball_in_over` = legal balls already bowled in the over + 1, derived from delivery order. A wide or
>   no-ball therefore shares the number of the next legal ball, and the value can be 7 in a miscounted over.
> - `legal_ball_number` = running count of legal balls in the innings (`None` for wides and no-balls).
>   It is **never clamped** and can exceed 120 after a 7-ball over; one first innings in the current
>   snapshot has 121.
> - The derived `<over>.<ball_in_over>` is checked against Cricsheet's `actual_delivery`. A disagreement
>   is recorded in `Match.warnings` and does **not** exclude the match.
> - An innings can **end early for normal reasons**: the chasing side reaches the target, or the side is
>   all out (see "Wickets and absent-hurt batters"). That is not a reduced-overs match.

*(The sentence "`legal_balls_bowled` … never exceeds 120" is removed; A8 replaces it.)*

## A5. `Innings` and `Match`

*Replace the `Match` bullet in section 1 with:*

> - `Innings` fields:
>   - `number`
>   - `batting_team`, `bowling_team` (both standardised), `batting_team_raw`
>   - `is_super_over`
>   - `target_runs`, `target_overs`: Cricsheet `target`, chasing innings only
>   - `absent_hurt`
>   - `miscounted_overs`: over → balls bowled, from Cricsheet
>   - `deliveries`
>
>   Derived values:
>   - `runs`
>   - `wickets_fallen`: recorded dismissals, never adjusted
>   - `legal_balls`: recorded, never clamped
>   - `all_out_at` = 10 − number of absent-hurt batters (the eventual threshold; it never rewrites earlier
>     states)
> - `Match` fields:
>   - `match_id`, `data_version`
>   - `season`, `season_label`: Cricsheet's raw label, e.g. `"2007/08"`
>   - `dates`; `date` is the first of them
>   - `venue`, `venue_raw`, `city`
>   - `teams`, `teams_raw`
>   - `toss`: `winner`, `decision`
>   - `result_type`: `"win"`, `"tie"` or `"no_result"`
>   - `winner`, `win_by`, `method`, `eliminator`
>   - `scheduled_overs`, `target`, `target_overs`
>   - `excluded_reasons`, `excluded_reason`, `problems`, `warnings`
>   - `innings`: the regular innings; `super_overs`: the super-over innings
>   - derived: `deliveries` (both regular innings, in order), `chasing_team`, `defending_team`
> - `excluded_reasons` lists **every** matching exclusion rule, in the order of the "Exclusion rules"
>   table. `excluded_reason` is the first of them (the primary reason), or `None` if the match is usable.
>   Dataset manifests count matches by primary reason.
> - `problems` lists the data problems behind `incomplete_data`. `warnings` lists irregularities that do
>   not exclude a match: miscounted overs, more than 120 legal balls in an innings, absent-hurt batters,
>   and numbering disagreements.

## A6. Name standardisation

*Replace the "Team names" and "Venue names" rows of the "Cricket rules" table with:*

> | Rule | Decision |
> |---|---|
> | Team names | Renamed franchises map to their current name: Delhi Daredevils → Delhi Capitals; Kings XI Punjab → Punjab Kings; Royal Challengers Bangalore → Royal Challengers Bengaluru; Rising Pune Supergiants → Rising Pune Supergiant. Different franchises are never merged: Deccan Chargers ≠ Sunrisers Hyderabad, Gujarat Lions ≠ Gujarat Titans; Pune Warriors and Kochi Tuskers Kerala are kept as they are. |
> | Venue names | Spelling and city variants and renamed grounds map to the ground's current Cricsheet name: Feroz Shah Kotla, Delhi → Arun Jaitley Stadium; Sardar Patel Stadium, Motera, Ahmedabad → Narendra Modi Stadium, Ahmedabad; Punjab Cricket Association Stadium, Mohali, Chandigarh → Punjab Cricket Association IS Bindra Stadium, Mohali, Chandigarh; Subrata Roy Sahara Stadium, Pune → Maharashtra Cricket Association Stadium, Pune; M Chinnaswamy Stadium, Bangalore → M Chinnaswamy Stadium, Bengaluru. Mullanpur (Maharaja Yadavindra Singh International Cricket Stadium, New Chandigarh) is a different ground and stays separate. |
> | Unknown names | Teams and venues not in these tables keep their raw names. The tables live in `ipl_core/names.py` and are tested. |

## A7. Effective wickets and absent-hurt batters

### Contract wording

*Add to section 1, after "Cricket rules":*

> ### Wickets and absent-hurt batters
>
> - `wickets_fallen`: recorded dismissals so far in the chase. `retired hurt` and `retired not out` are
>   excluded; `retired out` counts. It is never adjusted.
> - `declared_unavailable`: the number of absent-hurt batters treated as unavailable at this state.
>   - **Cricsheet gives no timestamp for absent-hurt unavailability.** It lists absent-hurt batters for
>     the whole innings. The point at which they count is therefore an **inference** made from this
>     dataset: the delivery on which the innings needs a batter who is unavailable.
>   - With *k* absent-hurt batters, that is the first delivery after which `wickets_fallen >= 10 − k`.
>     `declared_unavailable` is 0 before that delivery and *k* from it onwards.
>   - The inference determines the effective terminal point only. **Earlier states are never affected** by
>     an absent-hurt entry.
> - `effective_wickets_lost = wickets_fallen + declared_unavailable`.
> - `wickets_remaining = 10 − effective_wickets_lost`. This is the model feature.

*In the "Match state features" table, change the `wickets_remaining` row to:*

> | `wickets_remaining` | int | 10 − effective wickets lost (see "Wickets and absent-hurt batters") |

*In the `MatchState` bullet, add after "the features below plus":*

> `target`, `runs`, `legal_balls_bowled`, `wickets_fallen`, `declared_unavailable`, `effective_wickets_lost`,

### Why this rule cannot leak

The declaration point is computed only from dismissals recorded *up to* the current delivery. The
absent-hurt entry is used only at the moment the innings needs the missing batter. At that moment the
absence is genuinely known: no batter comes in. In the snapshot, all 6 absent-hurt chases end on exactly
that delivery (392197, 392202, 419114, 598066, 729293, 1175358).

**Consequence to note.** With Cricsheet data the declaration point always ends the chase, so the state at
that point is terminal. Non-terminal states are the only ones used for training and evaluation, and in
all of them `declared_unavailable = 0` and `wickets_remaining = 10 − wickets_fallen`. The decision
therefore changes terminal states and replay, not the training rows. It would only matter for the model
if a future data source recorded *when* a batter was declared unavailable.

### Tests

| Test | What it shows |
|---|---|
| `test_absent_hurt_changes_only_the_point_where_the_innings_needs_the_missing_batter` | The same chase with and without an absent-hurt entry: every point before the 9th wicket is identical. At the 9th wicket, `wickets_fallen = 9`, `declared_unavailable = 1`, `wickets_remaining = 0`, `chase_lost` |
| `test_no_point_depends_on_later_deliveries_or_on_absent_hurt_before_it_is_needed` | **Prefix check.** Each point before the declaration equals the final point of the same chase cut off after that delivery *and* stripped of its absent-hurt entry, i.e. only information available at the time |
| `test_real_absent_hurt_chase_has_no_leakage` | The same prefix check on the real fixture 1175358 (Bumrah absent hurt) |
| `test_two_absent_batters_end_the_innings_at_eight_wickets` | *k* = 2: the declaration happens at the 8th wicket; earlier points are unchanged |
| `test_absent_batter_never_needed_changes_nothing` | A chase won with an absent-hurt batter never needed: all points identical, `declared_unavailable = 0` throughout |
| `test_absent_hurt_contradicted_by_later_deliveries_is_reported` | Recorded deliveries after the declaration point are not used; they are counted and reported |
| `test_absent_hurt_affects_only_the_final_point_in_real_chases` (snapshot) | For all 6 real cases, removing the absent-hurt entry changes only the final point |

## A8. Terminal state at 120 legal balls

*Replace the "Terminal states and zero balls remaining" table and its first bullet in section 1 with:*

> A state is **terminal** at the first point where the chase is decided. Conditions are checked in this
> order:
>
> | Condition | `outcome` |
> |---|---|
> | `runs_remaining <= 0` (target reached; this includes the 120th legal ball) | `chase_won` |
> | `wickets_remaining == 0` (effective wickets lost reach 10) with `runs_remaining > 0` | `chase_lost` |
> | `legal_balls_bowled >= 120` with `runs_remaining > 0` | `chase_lost` |
>
> - `balls_remaining = 120 − legal_balls_bowled`.
> - The recorded legal-ball count is **not clamped**: 120 only decides when the chase is over.
> - States stop at the first terminal state. Any chase deliveries recorded after it are counted, reported
>   as a warning and never turned into states. There are none in the current snapshot.
> - Terminal states are excluded from training and evaluation and are never passed to the model. Their
>   displayed probability is 1.0 (`chase_won`) or 0.0 (`chase_lost`).
> - **Outcome consistency.** The terminal outcome must agree with the recorded winner (`chase_won` exactly
>   when the chasing team won). A match where it does not is excluded as `outcome_disagreement`. It is
>   never given a contradictory label.

*(The remaining bullets of that subsection, on `required_run_rate`, `current_run_rate` and ties, are
unchanged.)*

*Add a final row to the "Exclusion rules" table, and these bullets after it:*

> | `outcome_disagreement` | checked only when no rule above applies: the chase's terminal outcome (see "Terminal states") contradicts `info.outcome.winner`, for example a target reached only after 120 legal balls |
>
> - Every matching rule is recorded in `excluded_reasons`; the first in table order is the primary reason.
> - A chase that ends **without** a terminal state is not an `outcome_disagreement`; it is reported as a
>   warning (A10).
> - Excluded matches, including `outcome_disagreement`, stay fully parsed for audit and inspection. They
>   never produce training or evaluation states and are not replayable.

**Why the check runs last.** The chase rules assume a complete 20-over chase. Running them on a D/L or
reduced-overs match would flag spurious disagreements, so `outcome_disagreement` is checked only for
matches that pass every other rule.

**Explanation.** `Match.problems` records the explanation, for example:
`outcome disagreement: chase rules give chase_lost after chase delivery 120 (0/0, 120 legal balls,
target 6) but the recorded winner is Team B`. **No match in the current snapshot triggers it**; the
snapshot test's exclusion counts are unchanged.

### Tests

| Test | What it shows |
|---|---|
| `test_chase_is_terminal_at_120_legal_balls` | 120 dot balls: terminal `chase_lost` exactly at the 120th legal ball with `balls_remaining = 0`; every earlier point has `balls_remaining >= 1` |
| `test_illegal_delivery_after_119_legal_balls_is_not_terminal` | A wide after 119 legal balls keeps the chase open (`balls_remaining = 1`) |
| `test_target_reached_on_the_120th_ball_is_a_win` | Target reached on the 120th ball is checked first: `chase_won` |
| `test_seven_ball_over_reaches_120_legal_balls_early_and_count_is_not_clamped` | A chase with a 7-ball over records 121 legal balls. It is terminal at the 120th, the extra delivery is reported, and `Innings.legal_balls` stays 121 |
| `test_first_innings_anomaly_does_not_affect_the_chase` | 419155: the 121-ball first innings is kept, and the chase starts at 120 balls remaining |
| `test_real_chases_end_on_their_last_delivery_with_the_recorded_result` | 6 fixtures (including the 5- and 7-ball-over chases): the last delivery is the terminal point and agrees with the recorded winner; no non-terminal point has 0 runs, balls or wickets remaining |
| `test_five_ball_over_leaves_a_full_chase_undecided_and_reported` | Documents edge case A10.2: no terminal point, reported |
| `test_target_reached_after_120_legal_balls_is_flagged_and_excluded` | **Safeguard.** A 7-ball-over chase reaches its target only on the 121st legal ball, while the recorded winner is the chasing team. The match is excluded as `outcome_disagreement` with an explicit explanation. `chase_progress` refuses it, so it can never receive a contradictory label. All 121 legal balls and the winning runs stay recorded for audit, and `walk_chase` still shows the rule outcome |
| `test_recorded_loss_when_the_rules_give_a_win_is_flagged` | **Safeguard.** The opposite direction: target reached, but the recorded winner is the defending team |
| `test_seven_ball_over_chase_that_agrees_with_the_recorded_winner_stays_usable` | An anomalous over alone does not exclude a match |
| `test_other_exclusion_rules_take_precedence_and_skip_the_outcome_check` | A reduced-overs match with the same contradiction is only `reduced_overs` |
| `test_undecided_chase_is_not_an_outcome_disagreement` | A chase with no terminal point is not flagged; it stays an A10 case |
| `test_chase_rules_on_every_usable_chase` (snapshot) | All 1,185 usable chases end on their last recorded delivery with a terminal point that agrees with the recorded winner: 646 `chase_won`, 539 `chase_lost` |

## A9. Replay delivery labels (provisionally approved; to agree with the backend)

**Preferred design:** each replay delivery entry carries **both**:
- a concise display label (`event`), and
- the complete structured delivery data: `runs_batter`, `runs_extras`, `runs_total`, `extras`
  (category → runs) and `wickets` (list of `{kind, player_out}`).

The label is for display only, so the frontend never has to parse it. `ipl_core` owns the label function,
so the backend never derives labels itself:

```python
from ipl_core.labels import delivery_label     # provisional module path

delivery_label(delivery: Delivery) -> str       # the timeline's "event" field
```

**Grammar.** Tokens are joined by `+`, in this order, and each appears only when it applies:

| Token | Meaning |
|---|---|
| `W` or `<n>W` | dismissals that count as wickets |
| `wd` or `<n>wd` | Cricsheet's `wides` runs (`wd` = 1, `5wd` = a wide that ran to the boundary) |
| `nb` or `<n>nb` | Cricsheet's `noballs` runs |
| `<n>` | runs off the bat (shown alone as `0` when there is no other token) |
| `<n>b`, `<n>lb`, `<n>p` | byes, leg-byes, penalty runs |
| `rh` | a non-dismissal wicket entry (retired hurt / retired not out) |

**Examples.** The first eight are real deliveries in the fixtures:

| Delivery | Label |
|---|---|
| 1082591, ball 0.3: four off the bat | `4` |
| 1082591, ball 0.5: wide worth 2 | `2wd` |
| 1082591, ball 0.6: one leg-bye | `1lb` |
| 1304080, chase ball 8.3: no-ball + 4 byes | `nb+4b` |
| 1359480, chase ball 19.1: no-ball + 1 leg-bye | `nb+1lb` |
| 729309, chase ball 4.2: 2 wides + 5 penalty runs | `2wd+5p` |
| 1473469, chase ball 5.3: batter retires hurt | `rh` |
| 1473453, chase ball 18.5: 1 run, non-striker retired out | `W+1` |
| run out completing a run / stumped off a wide / no-ball hit for 4 | `W+1` / `W+wd` / `nb+4` |

Across the whole snapshot the grammar produces 52 distinct labels for 295,732 deliveries. The most common
are `1`, `0`, `4`, `2`, `6`, `W` and `wd`. Combined forms include `W+1` (399), `nb+1` (378), `nb+4`
(157), `W+wd` (58), `nb+1lb` (10) and `nb+4b` (9).

**Differences from revision 5's examples.** Byes and leg-byes carry their run count (`1lb`, not `lb`).
`rh` is new. Multi-run wides and no-balls keep Cricsheet's totals (`5wd`, `2nb`).

**Questions for the backend developer:**

1. Is a single `event` string enough, or should the replay entry also carry the `extras` dictionary?
2. Should `W` say who was dismissed? On ball 18.5 above, the dismissed player is the non-striker.
3. Is the module path `ipl_core.labels` acceptable?

## A10. Unresolved edge cases (no rules invented)

None of these occurs in the current snapshot. Each would surface as a reported warning or a failing
snapshot test, not as silently wrong data.

1. **A retired-hurt batter who never returns, leaving the chase short of 10 dismissals with no batter
   left.** Cricsheet records such a batter only as a `retired hurt` wicket entry, which is not a dismissal.
   Current behaviour: the chase ends with no terminal point and the warning "chase ends without a
   terminal point". The snapshot test requires every usable chase to end terminal, so a future snapshot
   containing this case fails visibly. A rule will be proposed only if it occurs.
2. **A chase of 20 complete overs that contains a 5-ball over** (119 legal balls) and falls short.
   Behaviour: no terminal point, reported as above
   (`test_five_ball_over_leaves_a_full_chase_undecided_and_reported`).
3. **A chase that ends without a terminal point** (cases 1 and 2) is **not** an `outcome_disagreement`,
   because no rule outcome exists to compare. It is reported by `chase_progress`, and in the full snapshot
   test it would fail visibly. How M3 treats such a chase is to be decided if one ever occurs.
4. **Ball-number disagreements** with `actual_delivery`: warnings only, as decided.

*(The former case "target reached only after the 120th legal ball" is now covered by the A8 safeguard.)*
