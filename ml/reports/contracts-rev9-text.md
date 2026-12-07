# `docs/contracts.md` revision 9: exact replacement text

**Proposal; not yet applied. To be reviewed together with the M8.2.1 results** (`m8-adaptive-report.md`). It
records how the 2026 season was used by the chronological adaptation experiment (milestone M8.2.1,
`ml/adaptive_experiment.py`, pre-registered in `ml/configs/m8-adaptive.yaml`). Candidate models were trained on
completed 2026 matches and scored on later ones. This was **research only**: no candidate from it becomes, or
can become, the production champion.

Revision 9 applies on top of revision 8 (`contracts-rev8-text.md`), which applies on top of revisions 7 and 6.
None is applied yet. Apply them in order 6, 7, 8, 9. Revision 9 replaces three pieces of revision 8 text:

1. Replace the status line (block R8-1) with block **R9-1**.
2. In section 1, "Data splits", replace the last table row (the 2026 row of block R8-2) with block **R9-2**.
3. In section 1, under **2026 season.**, replace the bullet "No longer independent evidence" with block
   **R9-3** (three bullets).

Everything else, revision 8's blocks R8-3 and R8-4 included, is unchanged. Splits, features, labels, the bundle
format, the quality gate and the champion are unchanged.

---

## R9-1. Status line

**Status: DRAFT for review (revision 9).** Agreed contracts let ML, backend/frontend and DevOps work
proceed in parallel. Change this file only by pull request, reviewed by both of us; bump the version
noted in the affected section.

Revision 8 (milestone M8.2) changed the role of the 2026 season. The champion was evaluated on it once
(`ml/reports/m8-holdout-report.md`). From then on 2026 is the simulated-live demonstration set, not an
untouched hold-out. Revision 9 (milestone M8.2.1) allows 2026 to be used, in date order, for research-only
adaptation experiments (`ml/reports/m8-adaptive-report.md`); their models never become the champion.
Splits, features and the bundle format are unchanged.

---

## R9-2. Section 1, "Data splits" (last table row)

| Simulated-live set (formerly the extra hold-out) | 2026 | **Evaluated once** (M8.2), then the **simulated-live demonstration** matches. Also used, in date order, by research-only adaptation experiments (M8.2.1). Never used for fitting, selecting or tuning the production champion, or by the quality gate. |

---

## R9-3. Section 1, "2026 season" (replaces the bullet "No longer independent evidence")

- **Research-only adaptation experiments.** 2026 may be used to study whether learning from completed
  matches of a season improves predictions on its later matches. Such an experiment:
  - is pre-registered in a frozen config (schedule, candidate training data and promotion thresholds) before
    any candidate is trained, and its runner refuses to run again under the same experiment name;
  - follows the season in date order: a candidate trains only on matches dated **before** the matches it
    predicts, with every state of a match on the same side, and is never scored on a match it trained on;
  - trains candidates on the train split (≤ 2022) plus completed 2026 matches only. The validation (2023)
    and test (2024–2025) splits are never used;
  - writes candidates and predictions only to its gitignored output directory, never to `models/`;
  - **never changes the production champion.** Its gate decisions are simulated. No candidate is packaged,
    written to `models/` or named in `champion.json`, and no candidate goes through the quality gate.

  The first such experiment is M8.2.1 (`ml/configs/m8-adaptive.yaml`, record
  `ml/reports/m8-adaptive-results.json`). A different design needs a new experiment name, config and output
  directory, and a review before it is run.
- **The M8.2 evaluation stands as recorded.** Adaptation experiments do not rerun, change or supersede
  it. `ml/reports/m8-holdout-results.json` and `ml/reports/m8-holdout-report.md` remain the original
  one-time evaluation of champion `20261205-lr-3c091d5c8cc8`, and the final report takes that champion's
  2026 numbers only from them. M8.2.1 reads the M8.2 record to confirm it uses the same `holdout.csv`, and
  changes nothing in it.
- **No longer independent evidence.** The 2026 results have been seen, the matches are shown in the
  simulated-live demo, and models have been trained on parts of the season. So 2026 is not independent
  evidence for any model selected or developed after the M8.2 evaluation, including any model trained on
  2026 matches. A production champion is evaluated on its own test split. It is never selected,
  tuned or promoted on 2026, and adaptation-experiment results are no reason by themselves to replace it. Any
  change to how the production model learns needs its own contract revision and a later season for evidence.
