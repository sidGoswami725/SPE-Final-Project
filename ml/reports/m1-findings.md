# M1 findings: Cricsheet IPL snapshot inspection

Interpretation of the generated report [`data-inspection.md`](data-inspection.md) (rerun with
`python ml/inspect_data.py`). Rules are those of `docs/contracts.md` revision 5. **No agreed decision has
been changed**; the items under "Decisions needed" are proposals for review.

## Summary

- Snapshot: `data/raw/ipl_json-20261202.zip`, 5,214,168 bytes,
  `sha256:46ff2f5e41147510a55502e52ea8761b216a319974cad907d6ff2d8c2d4be495`, 1,243 matches (2008-04-18 to
  2026-05-31), all Cricsheet JSON `data_version` 1.3.0, all `T20`, 20 overs, 6 balls per over.
- Excluded under the rev 5 rules: 58 matches (9 no result, 16 tie, 23 D/L, 10 reduced overs without D/L,
  0 incomplete data). **1,185 usable.**

| Split | Seasons | Usable matches | Non-terminal states (approx.) | Chase win rate |
|---|---|---|---|---|
| Train | 2008–2022 | 906 | 105,443 | 0.550 |
| Validation | 2023 | 71 | 8,428 | 0.451 |
| Test | 2024–2025 | 138 | 15,941 | 0.514 |
| Extra hold-out | 2026 | 70 | 8,081 | 0.643 |

## Confirmed consistent with the contract

- **`ball_in_over` derivation validated.** Derived from delivery order (legal balls already bowled in the
  over + 1, so wides and no-balls share the number of the next legal ball). Cricsheet 1.3.0 also records an
  `actual_delivery` string (`"<over>.<ball>"`) on every delivery; the derivation matches it on
  **295,732 / 295,732** deliveries (all innings, super overs included), including the 7-ball overs.
- **Targets:** `innings[1].target.runs` is present for every usable match and always equals the
  first-innings total + 1.
- **Outcomes:** every chase decided by the contract's terminal rules agrees with `info.outcome.winner`;
  no delivery is recorded after a chase is decided.
- **Legal balls:** no chase exceeds 120 legal balls. A penalty-only delivery (335988, ball 11.4) is a
  numbered legal ball, consistent with "legal = not a wide or no-ball".
- **Wickets:** kinds present are caught, bowled, run out, lbw, caught and bowled, stumped, hit wicket,
  `retired hurt` (19, not counted), `retired out` (6, counted), obstructing the field (4). `retired not out`
  does not occur. At most one wicket per delivery.
- **Seasons:** each season has a single Cricsheet label; the split labels `2007/08`, `2009/10` and `2020/21`
  map to the match-date years 2008, 2010 and 2020, as the contract specifies.
- **Reduced overs:** `info.overs` is 20 in every file, even for reduced matches, so only
  `target.overs < 20` detects them (the contract checks both). `target.overs` can be fractional (`9.2`).
- **Super overs:** only appear as innings 3+ (16 tied matches, one with two super overs), all excluded as
  `tie`.

## Decisions needed (proposals; contract unchanged until agreed)

1. **Chases ended by an absent-hurt batter (6 train matches).** 392197, 392202, 419114, 598066, 729293 and
   1175358 end at 9 wickets because a player was `absent_hurt` (innings-level metadata). The defending team
   won each match, so `label = 0` is correct, but none of the contract's terminal conditions fires: the last
   state stays non-terminal and the replay never shows a decided outcome.
   *Proposal:* treat the innings as all out when wickets fallen + number of `absent_hurt` players reaches 10
   (terminal, `chase_lost`). Alternatives: exclude the 6 matches, or leave as is.
2. **Combined extras on one delivery (28 deliveries).** `extras_type` is single-valued, but 15 deliveries
   are `noballs`+`byes`, 12 are `noballs`+`legbyes` and 1 is `penalty`+`wides`.
   *Proposal:* `extras_type` is the illegal kind (`noballs`/`wides`) when present, otherwise the single kind
   present; `runs_extras` keeps the full total. Legality and team runs are unaffected either way.
3. **Renamed venues.** The contract merges "spelling and city variants". Besides the spelling variant
   `M Chinnaswamy Stadium, Bangalore` / `…, Bengaluru`, four grounds appear under an old and a new name:

   | Old raw name (seasons) | Current raw name (seasons) |
   |---|---|
   | Feroz Shah Kotla, Delhi (2008–2019) | Arun Jaitley Stadium (2021–2026) |
   | Sardar Patel Stadium, Motera, Ahmedabad (2010–2014) | Narendra Modi Stadium, Ahmedabad (2015–2026) |
   | Punjab Cricket Association Stadium, Mohali, Chandigarh (2008–2014) | Punjab Cricket Association IS Bindra Stadium, Mohali, Chandigarh (2015–2023) |
   | Subrata Roy Sahara Stadium, Pune (2012) | Maharashtra Cricket Association Stadium, Pune (2013–2022) |

   *Proposal:* merge each pair under the current name (same ground). Keep
   `Maharaja Yadavindra Singh International Cricket Stadium, New Chandigarh` (Mullanpur, 2024–) separate
   from the PCA Mohali stadium, although its `info.city` is sometimes `Mohali`.
4. **Team names beyond the contract's two examples.**
   *Proposal:* `Royal Challengers Bangalore` → `Royal Challengers Bengaluru` (franchise renamed in 2024; without
   it, RCB is an unseen team in every test match), and `Rising Pune Supergiants` (2016) →
   `Rising Pune Supergiant` (2017 spelling). Keep defunct franchises separate and unmerged: Deccan Chargers
   (not Sunrisers Hyderabad), Gujarat Lions (not Gujarat Titans), Pune Warriors, Kochi Tuskers Kerala.
5. **Reason precedence.** 30 excluded matches match more than one rule (D/L matches always also have
   `target.overs < 20`; one-innings matches are also `no_result`). Which matches are excluded does not
   change, only the reason reported. *Proposal:* first matching rule in the contract's table order
   (`no_result`, `tie`, `dls_or_revised_target`, `reduced_overs`, `incomplete_data`), as used in the report.

## For information (no action proposed)

- **Miscounted overs:** 4 usable chases (all train, 2008–2018) contain an umpire-miscounted over of 7 or 5
  legal balls (Cricsheet `miscounted_overs`). None exceeds 120 legal balls; features use legal-ball counts,
  so they are unaffected. `ball_in_over` can be 7 in these overs.
- **Venues unseen in training:** Barsapara (Guwahati) and Ekana (Lucknow) from 2023 and Mullanpur from 2024
  appear in validation/test/hold-out but not in train. The contract's one-hot `handle_unknown="ignore"` covers
  them (all-zero venue columns).
- **Outcome drift:** the chase win rate varies widely by split (0.451 in validation, 0.643 in 2026), which
  matters when reading the base-rate comparison in the quality gate.
- **Licence:** the frozen evaluation set and replay matches (M5) are committed Cricsheet files, so their
  directories are covered by the ODC-BY notice in `data/README.md`.
- Unused metadata: `info.city` is missing for 51 matches (UAE venues), and `replacements` (impact player),
  `review`, `powerplays` and `runs.non_boundary` are present but not needed by the contract.
