# Cricsheet snapshot (packaged data)

`ipl_json-20261202.zip` is the exact Cricsheet archive the champion model was trained and evaluated on.
It is committed so that the backend image can be built reproducibly anywhere (Jenkins, a fresh clone)
without downloading: Cricsheet replaces its archive in place, and automated downloads from cricsheet.org
receive a bot-protection page instead of the zip.

| | |
|---|---|
| Source | <https://cricsheet.org/downloads/ipl_json.zip> (Cricsheet, <https://cricsheet.org>) |
| Retrieved | 2026-12-02T13:14:42Z by `ml/download_data.py --record` (server `Last-Modified`: Tue, 03 Nov 2026 18:10:30 GMT) |
| Size | 5,214,168 bytes |
| Archive checksum | `sha256:46ff2f5e41147510a55502e52ea8761b216a319974cad907d6ff2d8c2d4be495` |
| Contents checksum | `sha256:924c5d61ea2be49988bb8303c2657cdedeead38aef1efafba931ef200bdbcf32` (SHA-256 over sorted lines `<member name> <member sha256>\n`) |
| Contents | 1,243 IPL match files (Cricsheet JSON format 1.3.0, seasons 2008–2026), `LICENSE.txt`, `README.txt` |
| Used for | Historical Replay (usable 2008–2025 matches: 1,115) and Simulated Live (usable 2026 matches: 70, file checksum `sha256:f542bfd6ad0e59168073701f66344e38299645d4c778a4116f9bc6f2c212cc59`) |

The authoritative values are in `data/manifest.yaml`; the model bundle's `metadata.json` records the same
archive checksum. `scripts/prepare_dataset.py` verifies the archive checksum, the contents checksum and the
file count before extracting, and the backend image build fails on any mismatch.

## Licence and attribution

The data is made available by Cricsheet under the **Open Data Commons Attribution License (ODC-BY 1.0)**;
the full licence text is `LICENSE.txt` inside the archive and is shipped with the extracted data in the
backend image (`/app/data/ipl_json/LICENSE.txt`).

Attribution: *Ball-by-ball data from Cricsheet (<https://cricsheet.org>), used under ODC-BY 1.0.*

## Replacing the snapshot

Only with a new model training run: download the new archive, record it with
`python ml/download_data.py --record` (which rewrites `data/manifest.yaml`), retrain, update
`SIMULATED_LIVE_DATASET_SHA256` in `backend/Dockerfile` if the 2026 files change, and replace the zip here.
Keep exactly one archive in this directory, the one named by `data/manifest.yaml`.
