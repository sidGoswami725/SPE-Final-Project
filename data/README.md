# Data

## Source and licence

Contains information from [Cricsheet](https://cricsheet.org/) which is made available under the
[ODC Attribution License](https://opendatacommons.org/licenses/by/1-0/) (ODC-BY 1.0).

All match data used by this project comes from Cricsheet's IPL ball-by-ball archive
(<https://cricsheet.org/downloads/ipl_json.zip>, JSON format). Any Cricsheet match files committed to this
repository (the frozen evaluation set in `eval/` and the replay matches in `replay/`) are unmodified copies,
redistributed under the same licence. The full licence text ships with every download as `LICENSE.txt`.

## Layout

| Path | Tracked | Contents |
|---|---|---|
| `manifest.yaml` | yes | The exact snapshot used for training: source URL, retrieval time, upstream Last-Modified, archive size and SHA-256, file count and a contents checksum |
| `raw/` | **no** (gitignored) | The downloaded archive (`ipl_json-<YYYYMMDD>.zip`) and its extraction (`ipl_json/`). Kept on the training machine only |
| `fixtures/` | yes | Small real Cricsheet matches used by the `ipl_core` tests |
| `eval/validation-v1/` | yes | Frozen quality-gate evaluation set: the 74 original 2023 match files, `manifest.json`, `README.md` (`docs/contracts.md`, section 7; written once by `ml/freeze_eval_set.py`) |
| `eval/validation-v2/` | yes | Frozen quality-gate evaluation set for between-season retraining (amendment A11): the 145 original 2024–2025 match files, `manifest.json`, `README.md` (written once by `ml/freeze_eval_set.py --name validation-v2`) |
| `replay/` | yes | Curated matches for historical replay (`docs/contracts.md`, section 3) |

## Reproducing the snapshot

From the repository root, with the ML environment active:

```bash
python ml/download_data.py      # verifies data/raw/<archive> against manifest.yaml (downloads it if missing), extracts it
python ml/inspect_data.py       # regenerates ml/reports/data-inspection.md from the verified archive
```

Cricsheet replaces its archive in place. A re-download reproduces the snapshot only while upstream is
unchanged; otherwise `download_data.py` stops with a checksum mismatch, and the original archive must be
restored from a backup. Taking a new snapshot is a deliberate dataset update:
`python ml/download_data.py --record` rewrites `manifest.yaml`.
