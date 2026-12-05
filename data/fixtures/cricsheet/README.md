# Cricsheet test fixtures

Unmodified match files copied byte-for-byte from the snapshot in `data/manifest.yaml`
(`sha256:46ff2f5e…d4be495`, retrieved 2026-12-02). They are Cricsheet data under the ODC-BY licence; see
`data/README.md`. The file name is the Cricsheet match id. Used by `ipl_core/tests/test_parse_fixtures.py`.

| Match | Date | Why it is here |
|---|---|---|
| 1082591 | 2017-04-05 | Normal usable match; wide sharing the next ball's number; `Royal Challengers Bangalore` → `Royal Challengers Bengaluru` |
| 1304080 | 2022-04-22 | No-ball + 4 byes on one delivery (chase, ball 8.3) |
| 1359480 | 2023-04-03 | No-ball + leg-bye on one delivery (chase, ball 19.1) |
| 729309 | 2014-04-27 | Penalty + wides on one delivery (chase, ball 4.2) |
| 335988 | 2008-04-22 | Penalty-only legal ball (chase, 11.4); Deccan Chargers kept separate; `Delhi Daredevils` alias |
| 1473469 | 2025-04-16 | Retired hurt in the chase (not a wicket); tie decided by one super over |
| 1473453 | 2025-04-04 | Retired out in the chase (a wicket) |
| 1175358 | 2019-03-24 | Chase ends at 9 wickets: one batter absent hurt |
| 335994 | 2008-04-27 | 7-ball (miscounted) over in the chase |
| 336015 | 2008-05-11 | 5-ball (miscounted) over in the chase |
| 419155 | 2010-04-15 | 7-ball over giving a first innings of 121 legal balls |
| 1216517 | 2020-10-18 | Tie with two super overs (6 innings); `Kings XI Punjab` alias |
| 980943 | 2016-04-26 | D/L revised target (also reduced overs); `Rising Pune Supergiants` alias |
| 1426298 | 2024-05-11 | Reduced overs (16) without D/L |
| 1359519 | 2023-05-03 | No result with only one innings (also incomplete data) |
| 1473481 | 2025-04-26 | No result after two innings |
| 734039 | 2014-05-25 | Renamed venue (`Punjab Cricket Association Stadium` → `… IS Bindra Stadium`); two team aliases |
