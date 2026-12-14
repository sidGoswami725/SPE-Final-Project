# Frozen quality-gate evaluation set `validation-v2`

Between-season retraining regression set (docs/contracts.md amendment A11): the 2024 and 2025 seasons, for comparing a candidate trained up to 2023 with the champion trained up to 2022 on the same matches, which neither was trained on. These seasons were the champion's one-time M4 test set and were reported before this set existed, so gate results on it compare models operationally; they are not independent evaluation evidence. A candidate selected with this set has no untouched test season left: 2026 was used by the M8.2 evaluation and the M8.2.1 adaptation experiment.

- **Contents:** the 145 original Cricsheet match files of the 2024, 2025 IPL seasons, copied byte for byte
  from the recorded snapshot (`data/manifest.yaml`, archive `sha256:46ff2f5e41147510a55502e52ea8761b216a319974cad907d6ff2d8c2d4be495`). 138 matches are
  usable; the others are excluded by the contract's rules (counts in `manifest.json`).
- **Integrity:** `manifest.json` lists every file's SHA-256 and the set checksum (SHA-256 over sorted lines
  `<file> <sha256>`). `ml/quality_gate.py` pins the set checksum and verifies every file before scoring.
- **Never modified.** A new evaluation set gets a new directory name (`docs/contracts.md`, section 7).
- Written by `ml/freeze_eval_set.py`; `python ml/freeze_eval_set.py --verify` rebuilds it and checks it is
  byte-identical.

## Licence

Contains information from [Cricsheet](https://cricsheet.org/) which is made available under the
[ODC Attribution License](https://opendatacommons.org/licenses/by/1-0/) (ODC-BY 1.0). The files are
unmodified copies.
