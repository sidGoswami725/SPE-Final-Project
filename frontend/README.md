# Frontend: simulated-live replay dashboard

React + Vite + TypeScript single-page app. It replays historical IPL chases ball by ball: pick a match,
start the replay, and watch the score, chase situation and the model's win probability update.

**It is a historical replay, not live cricket.** Every value shown comes from the backend's precomputed
timeline (`GET /api/matches/{id}/replay`). The browser makes no request per ball.

## Requirements

- Node.js **>= 22.12** (developed with Node 26.14, npm 11.21)
- The FastAPI backend (see [`../backend/README.md`](../backend/README.md)), on `127.0.0.1:8000` by default

## Run

```bash
# 1. backend, from the repository root
../.venv/bin/uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000

# 2. frontend
cd frontend
npm ci            # or: npm install
npm run dev       # http://127.0.0.1:5173
```

In development, Vite proxies `/api`, `/health` and `/version` to the backend, so the app needs no CORS
setup. If the backend runs elsewhere, set `BACKEND_URL`:

```bash
BACKEND_URL=http://127.0.0.1:8010 npm run dev
```

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Development server with the API proxy |
| `npm test` | Unit tests (Vitest) |
| `npm run typecheck` | `tsc --noEmit` (strict) |
| `npm run build` | Type check, then a production build into `dist/` |
| `npm run preview` | Serve `dist/` with the same proxy (also honours `BACKEND_URL`) |

In production, serve `dist/` behind a reverse proxy that forwards `/api`, `/health` and `/version` to
the backend.

## How it works

```
src/
  api/          types.ts (backend response shapes), client.ts (fetch wrapper, readable errors)
  hooks/        useApi (load/abort/retry), useBackendStatus (polls /health every 10 s),
                useHashRoute (#/, #/match/<id>, #/match/<id>/replay), usePlayback (the one timer)
  lib/          playback.ts (pure playback reducer), frames.ts (timeline -> one view per position),
                chart.ts (graph helpers), format.ts
  components/   MatchListPage, MatchOverviewPage, ReplayPage, Dashboard (cards and banners),
                PlaybackControls, ProbabilityChart, Notice, StatusBar
  test/         a real backend timeline used by the unit tests
```

- **Match list.** Loads `GET /api/matches` once. The season and team filters live in the URL hash, so
  the browser's back button and the "All matches" links return to the same filtered list. The list
  never loads timelines.
- **Replay.** The page fetches the match and its full timeline once. `buildFrames` precomputes the
  dashboard state for every playback position. Playback is a pure reducer (`ready → playing ⇄ paused →
  finished`). `usePlayback` owns the only `setInterval`, which runs only while playing: 1 entry per
  second at 1x, and 0.5x–8x speeds. Entries are revealed strictly in timeline order. Reset returns to
  the start and keeps the chosen speed.
- **Win probability.** Shown only from the start of the chase. It is always the *chasing team's*
  probability, exactly as sent by the backend: 1 or 0 once the chase is decided, and never recomputed.
  The first innings has no probability, and the graph does not plot it.
- **Graph.** Hand-written SVG with no chart library. x = legal balls in the chase on a fixed 20-over
  axis, so the axis does not reveal how long the chase lasts. Only revealed balls are drawn. Wides and
  no-balls show as vertical steps, and wickets are hollow markers. Hover or the arrow keys show the
  value at each ball, and "Show as a table" lists every point.

## Limitations

- In development, React StrictMode mounts each page twice, so each fetch runs twice. Production
  builds fetch once.
- The API client includes `predict()` for `POST /api/predict`, but no screen uses it: the replay reads
  only the timeline.
- Team colours are fixed by role (orange = batting first, blue = chasing), not by franchise.
