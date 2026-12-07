# `docs/contracts.md` revision 8: exact replacement text

**Proposal; not yet applied.** It records the 2026 hold-out policy decided before milestone M8 (simulated
live): the champion is evaluated on 2026 **once**, and 2026 then becomes the simulated-live demonstration set.
The evaluation itself is `ml/evaluate_holdout.py` and its report `m8-holdout-report.md`.

Revision 8 applies on top of revision 7 (`m5-design-proposal.md`, Part C), which applies on top of revision 6
(`contracts-rev6-text.md`). Neither is applied yet. The blocks below touch only text that revisions 6 and 7
leave unchanged, so they can be applied in the same documentation PR, in order 6, 7, 8:

1. Replace the status line at the top with block **R8-1**.
2. In section 1, "Data splits", replace the table and the sentence after it with block **R8-2**.
3. In section 3, "Replay data", add block **R8-3** as the last bullet.
4. In section 7, "Frozen evaluation set", replace the last bullet with block **R8-4**.

All other sections are unchanged.

---

## R8-1. Status line

**Status: DRAFT for review (revision 8).** Agreed contracts let ML, backend/frontend and DevOps work
proceed in parallel. Change this file only by pull request, reviewed by both of us; bump the version
noted in the affected section.

Revision 8 (milestone M8.2) changes the role of the 2026 season. The champion was evaluated on it once
(`ml/reports/m8-holdout-report.md`). From then on 2026 is the simulated-live demonstration set, not an
untouched hold-out. Splits, features and the bundle format are unchanged.

---

## R8-2. Section 1, "Data splits"

| Split | Seasons | Used for |
|---|---|---|
| Train | ≤ 2022 | Fitting models |
| Validation | 2023 | Model selection, hyper-parameters, **the quality gate's frozen evaluation set** |
| Test | 2024–2025 | **Final evaluation only.** Never used for selection, tuning or the quality gate. Reported once per release candidate in the final report. |
| Simulated-live set (formerly the extra hold-out) | 2026 | **Evaluated once** (M8.2), then the **simulated-live demonstration** matches. Never used for fitting, selection, tuning or the quality gate. |

The exact boundaries are recorded in each bundle's metadata. `ipl_core.splits` still names the 2026 split
`holdout`, so data files and code keep their names.

**2026 season.**
- **The one-time evaluation.** The champion `20261205-lr-3c091d5c8cc8` was evaluated on the 70 usable
  2026 matches (8,081 non-terminal states) exactly once, by `ml/evaluate_holdout.py`. Its tracked record,
  `ml/reports/m8-holdout-results.json`, makes the script refuse a second evaluation. `--reproduce` only
  confirms the recorded numbers.
- **Selected matches.** The 74 matches of the season were checked against the eligibility the snapshot
  gives: 70 usable and 4 excluded under the exclusion rules above (no result, reduced overs, a tie, and
  DLS). The script stops if this ever differs.
- **The champion was not changed.** It was not retrained, tuned or replaced because of these results, and
  they are not written into the bundle.
- **No longer independent evidence.** The 2026 results have been seen, and the matches are shown in the
  simulated-live demo. So 2026 is not independent evidence for any model selected or developed after the
  evaluation. A future model is evaluated on its own test split, and no model is selected or tuned on 2026.
- **Final report.** It cites the 2026 numbers from `m8-holdout-report.md` as a one-time extra evaluation of
  this champion only.

---

## R8-3. Section 3, "Replay data" (new last bullet)

- Historical replay serves seasons 2008–2025 only. The 2026 season (section 1) is reserved for the
  simulated-live feature, specified in a later revision. Its matches are the original Cricsheet files of the
  recorded snapshot, unmodified, and the same files the one-time evaluation verified.

---

## R8-4. Section 7, "Frozen evaluation set" (replaces the last bullet)

- The 2024–2025 test seasons and the 2026 simulated-live season are **not** part of it (section 1).
