# Frontend: Historical Replay and Simulated Live

React + Vite + TypeScript single-page app with two modes, both showing the model's win probability for the
chasing team:

- **Historical Replay** (2008–2025): pick a completed match and replay it ball by ball in the browser from
  its precomputed timeline (`GET /api/matches/{id}/replay`).
- **Simulated Live** (2026): watch a completed 2026 match unfold as if it were live. The backend reveals
  one entry at a time (`/api/simulated-live/*`); the browser never holds anything that has not been revealed.

**Neither mode is live cricket.** Every match is historical, and Simulated Live always shows "Historical
2026 match · not a live feed".

## Requirements

- Node.js **>= 22.12** (developed with Node 26.14, npm 11.21)
- The FastAPI backend (see [`../backend/README.md`](../backend/README.md)), on `127.0.0.1:8000` by default.
  Simulated Live needs `SIMULATED_LIVE_DATA_DIR` and `SIMULATION_SECRET` on the backend; without them its
  pages show the backend's 503 message and Historical Replay works as usual.

## Run

```bash
# 1. backend, from the repository root (Simulated Live variables optional)
export SIMULATED_LIVE_DATA_DIR=data/raw/ipl_json
export SIMULATION_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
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
| `npm test` | Unit and component tests (Vitest, no browser needed) |
| `npm run typecheck` | `tsc --noEmit` (strict) |
| `npm run build` | Type check, then a production build into `dist/` |
| `npm run preview` | Serve `dist/` with the same proxy (also honours `BACKEND_URL`) |

In production, serve `dist/` behind a reverse proxy that forwards `/api`, `/health` and `/version` to
the backend.

## Routes

| Hash | Page |
|---|---|
| `#/` (`?season=&team=`) | Historical Replay: choose a match (filters live in the URL) |
| `#/match/<id>` | Match overview: teams, toss, scorecard, result |
| `#/match/<id>/replay` | Historical Replay of the match |
| `#/live` | Simulated Live: choose a 2026 match (no results listed) |
| `#/live/<id>` | Simulated Live session for the match |

## How it works

```
src/
  api/          client.ts (fetch wrapper, readable errors), live.ts (Simulated Live endpoints), types.ts
  hooks/        useApi, useBackendStatus (polls /health), useHashRoute, usePlayback (replay timer),
                useLiveSession (one Simulated Live controller per match page)
  lib/          frames.ts (timeline -> view per position), playback.ts (replay reducer),
                matchView.ts (the shared view model), liveSession.ts, liveController.ts,
                deliveries.ts (ball labels, overs), chart.ts, format.ts, matchList.ts, teams.ts
  components/
    match/      shared by both modes: MatchHeader, ModeBadge, Scoreboard, DeliveryTimeline, Transport,
                Team, Icon
    matches/    FixtureCard (match lists of both modes)
    live/       LiveMatchListPage, LivePage, LiveControls, LiveSessionNotice, LiveDisclaimer
                MatchListPage, MatchOverviewPage, ReplayPage, PlaybackControls, ProbabilityChart, ...
  test/         real backend responses used by the tests (a replay timeline; a full Simulated Live session)
```

### One match view for both modes

Both modes build the same `MatchView` (`lib/matchView.ts`) and render it with the same components:
header and mode badge, scoreboard, win-probability bar and chart, ball-by-ball timeline, and the controls
bar. `historicalView` builds it from a replay frame. `liveView` builds it from the server session and the
entries revealed so far, using the same frame builder (`buildFrames`), so both modes read entries the
same way. Only the controls differ.

### Historical Replay

The page fetches the match and its full timeline once. `buildFrames` precomputes the view for every
playback position. Playback is a pure reducer (`ready → playing ⇄ paused → finished`). `usePlayback`
owns the only timer, which runs only while playing: 1 entry per second at 1x, with 0.5x–8x speeds. Entries
are revealed strictly in timeline order. Reset returns to the start and keeps the speed; "Jump to chase"
skips the first innings.

### Simulated Live

`LiveController` (`lib/liveController.ts`, plain TypeScript, no React) runs one session:

- **Every entry comes from the backend.** Play is a chain: the next `advance` is scheduled only after the
  previous response has been applied, and the speed is the pause between requests. Nothing is preloaded,
  and the full timeline is never fetched.
- **One request at a time.** Actions while a request is in flight are ignored, so double clicks or a fast
  timer never send two advances.
- **The cursor is opaque.** The latest response's `cursor` is sent back exactly as received (never parsed
  or changed). It is also kept in `sessionStorage` under `ipl.simulatedLive.v1.<id>` for reload recovery.
- **Responses must follow on.** An `advance` is accepted only if it is the same session, the next position
  and that position's entry. Anything else is resynchronised through `GET .../state`.
- **Innings break.** Playback pauses there automatically. The target appears, and "Continue to the chase"
  resumes. The win probability appears from the chase start and is the backend's value, never recomputed.
- **Reload.** A stored cursor is restored through `GET .../state`, and the session waits for the user.
  A new session is never started without the user.
- **Errors.**
  - A network error, `503` or `5xx` pauses playback and keeps the cursor. Retry sends the same request with
    the same cursor, so nothing is skipped.
  - A `409` on advance is checked with `state`: either the match has finished (the result is shown), or
    the model or data changed (the session has ended).
  - `400`, `404`, `410` and `422` end the session and delete the stored cursor. The page explains what
    happened and offers "Start a new simulation". There is no silent reset.
- **Leaving the page** disposes of the controller: its timer stops, and late responses are ignored.

The list and the page show only pre-match facts until they are revealed: teams appear alphabetically
with neutral colours until the first ball shows the batting order, and no result or target is listed.
There is no progress bar, because it would give away how many balls are left; a phase indicator
(1st innings, Break, Chase, Result) shows progress instead.

### Ball numbers and overs

Labels are the backend's `over` and `ball_in_over` (Cricsheet's `over.ball`). `ball_in_over` counts the
legal balls already bowled in the over, plus one, so a wide shares its number with the next legal ball, and
a recorded 7-ball over shows `10.7`. Scoreboard overs come from the latest delivery's position
(`oversAfter`): an over is complete after its sixth legal ball (`11.0`), even when the umpire allowed a
seventh. The backend computes overview and scoreboard overs the same way. Legal-ball counts, chart
positions and `balls_remaining` are not changed.

### Graph

Hand-written SVG with no chart library. x = legal balls in the chase on a fixed 20-over axis, so the axis
does not reveal how long the chase lasts. Only revealed balls are drawn. The area above 50% is shaded in
the chasing team's colour and below it in the other team's; wickets are hollow rings. Hover or the arrow
keys show the value at each ball, and "Show as a table" lists every point.

## Design

- **Typeface.** Archivo variable font (SIL Open Font License, `public/fonts/Archivo-OFL.txt`), self-hosted
  as one Latin subset (`archivo-variable-latin.woff2`, about 82 KB), with tabular figures for scores.
- **Colours.** Dark broadcast style. Team colours mean a role, not a franchise: **orange = batted first**,
  **blue = chasing**, always with the team abbreviation. Wickets use a "W" label and hollow rings, so they do
  not rely on red alone.
- **Layout.** Tested at 390, 768 and 1280 px. On desktop the controls bar sits below the match view; on
  phones it is pinned to the bottom with safe-area padding, and the page reserves space for it.
- **Motion.** Score changes and the live dot animate briefly; `prefers-reduced-motion` turns animation off.

## Tests

```bash
npm test            # Vitest: 143 tests, node environment, no DOM library
npm run typecheck
npm run build
```

- Logic tests: playback, frames, chart helpers, formats, deliveries and overs (including 7-ball and 5-ball
  overs), and the match view model.
- Simulated Live tests use a **real captured session** (`src/test/live-1527674.json`) and a fake stateless
  server built from it. They cover cursor propagation, no overlapping requests, the innings break, chase
  predictions, finish, reload recovery, and 409, 410, 400, 503 and network errors.
- Component tests render pages with `react-dom/server` and check what each phase shows, and what it must not
  show yet: no target before the break, no probability before the chase, no result before the end.

## Limitations

- In development, React StrictMode mounts each page twice, so each fetch runs twice; the first Simulated Live
  `state` request on a reload is aborted. Production builds fetch once.
- The API client includes `predict()` for `POST /api/predict`, but no screen uses it.
- Simulated Live sessions expire on the backend (`SIMULATION_TTL_SECONDS`); an expired session asks for a
  new simulation. A restored session survives a reload only within the same tab (`sessionStorage`).
