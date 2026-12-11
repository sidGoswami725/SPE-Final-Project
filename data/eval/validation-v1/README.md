# Frozen quality-gate evaluation set `validation-v1`

Development-validation / regression set. These are the same 2023 matches used to select the M4 model. Gate results on this set compare a candidate with the champion operationally; they are not independent evaluation evidence. Independent evidence for a bundle is its recorded 2024-2025 test result, where one exists.

- **Contents:** the 74 original Cricsheet match files of the 2023 IPL season, copied byte for byte
  from the recorded snapshot (`data/manifest.yaml`, archive `sha256:46ff2f5e41147510a55502e52ea8761b216a319974cad907d6ff2d8c2d4be495`). 71 matches are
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
