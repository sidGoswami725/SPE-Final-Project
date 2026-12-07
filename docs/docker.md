# Containers: images, Compose and Docker Hub

Two images run the application. The browser talks only to the frontend, which serves the React build
and forwards the API on the same origin.

```
browser ──► frontend (Nginx, :8080) ──/api, /health, /version──► backend (FastAPI/Uvicorn, :8000)
                 serves React dist/                                 champion model + Cricsheet snapshot
```

| Image | Dockerfile (context) | Base | Runs as | Port | Contents |
|---|---|---|---|---|---|
| `ipl-backend` | `backend/Dockerfile` (repository root) | `python:3.12.16-slim` (the model's training Python) | uid 10001 | 8000 | FastAPI app, `ipl_core` with the bundle's exact ML runtime, `models/` (champion + `champion.json`), the verified Cricsheet snapshot at `/app/data/ipl_json` |
| `ipl-frontend` | `frontend/Dockerfile` (`frontend/`) | `nginxinc/nginx-unprivileged:1.28.2-alpine` | uid 101 | 8080 | Vite production build; Nginx proxy to `${BACKEND_UPSTREAM}` |

Build targets: `backend/Dockerfile` has `runtime` (deployable) and `test` (runs the `ipl_core`, backend
and `ml` test suites, including the snapshot tests, against the packaged data). `frontend/Dockerfile`
has `runtime` and `test` (Vitest + strict type check; the build fails if they fail).

## Data in the backend image

The image is built from a committed, checksum-pinned Cricsheet archive in `data/snapshots/`, never from
a download (Cricsheet replaces its archive in place, and automated downloads are refused by its bot
protection). `scripts/prepare_dataset.py` checks the archive against `data/manifest.yaml` (archive
SHA-256, contents checksum, JSON file count, safe paths) and extracts it; any mismatch fails the build.
Historical Replay (2008–2025) and Simulated Live (2026) both read `/app/data/ipl_json`, and the image pins
the Simulated Live file checksum (`SIMULATED_LIVE_DATASET_SHA256`).

## Variables and secrets

Backend (set in the image unless noted):

| Variable | Value in the image | Notes |
|---|---|---|
| `MODEL_DIR` | `/app/models` | Bundle chosen by `models/champion.json` |
| `MODEL_VERSION` | unset | Set at run time only to pin another bundle |
| `REPLAY_DATA_DIR` | `/app/data/ipl_json` | Historical Replay data |
| `SIMULATED_LIVE_DATA_DIR` | `/app/data/ipl_json` | Simulated Live data (2026 matches) |
| `SIMULATED_LIVE_DATASET_SHA256` | the snapshot's 2026 checksum | Simulated Live refuses different files |
| `GIT_COMMIT`, `BUILD_TIME` | build arguments | Reported by `/version`; empty means `null` |
| `SIMULATION_SECRET` | **never in the image** | **Required at run time** (>= 32 characters, same on every replica) |
| `SIMULATION_TTL_SECONDS` | unset (app default 21600) | Optional |

Frontend: `BACKEND_UPSTREAM` (default `backend:8000`; in Kubernetes, the backend Service name and port).

**`SIMULATION_SECRET` handling**

- Production: supplied explicitly (shell environment or a gitignored `.env`, see `.env.example`).
  `compose.yaml` refuses to start without it. The images contain no secret and no fallback.
- Local development only: `docker compose --env-file compose.dev.env up` uses the committed, publicly
  known development secret. It is never used unless that file is named on the command line.
- Kubernetes (next task): a Kubernetes Secret, exposed to the pods as `SIMULATION_SECRET`.
- Vault (deferred task): Vault stores the secret, and the pods receive it as the same
  `SIMULATION_SECRET` environment variable (for example through the Vault Agent injector or a synced
  Kubernetes Secret). The images and the application do not change.

## Run with Compose

```bash
# production-style, once: cp .env.example .env, then set SIMULATION_SECRET= in .env (gitignored,
# read automatically by Compose) to the output of:
python -c "import secrets; print(secrets.token_urlsafe(48))"
docker compose up --build -d          # refuses to start while SIMULATION_SECRET is empty or unset
# local development only
docker compose --env-file compose.dev.env up --build
```

The secret check applies to every Compose command, not only `up`: `ps`, `logs` and `down` also fail
with "required variable SIMULATION_SECRET is missing" unless the secret comes from `.env`, the shell
environment, or the same `--env-file` used for `up` (for the development stack:
`docker compose --env-file compose.dev.env down`). Keeping it in `.env` makes all commands work.
`--env-file compose.dev.env` replaces `.env` (it is not merged), so the development stack never picks
up the production secret, and vice versa. `.env` files never reach Git or an image build context
(`.gitignore`, both `.dockerignore` files).

`docker compose up --build` builds without commit metadata, so `/version` reports `git_commit: null`;
export `GIT_COMMIT="$(git rev-parse HEAD)"` and `BUILD_TIME` first, or run the SHA-tagged images
from `scripts/build-images.sh` (below).

Open <http://localhost:8080> (`FRONTEND_PORT` changes the host port). The backend is not published to the
host; `http://localhost:8080/health` and `/version` reach it through Nginx. Both services have health
checks; the frontend starts once the backend is healthy (model and data loaded). Memory limits:
backend 512 MiB, frontend 128 MiB. Measured on Docker Desktop (Dec 7): backend about 265 MiB idle and a 291 MiB peak
(startup plus a 16-client load test, about one CPU core in use); frontend about 10 MiB.

```bash
docker compose ps                     # health status
docker compose logs -f backend
docker compose down
```

## Tests in containers

```bash
docker build -f backend/Dockerfile --target test -t ipl-backend-test .
docker run --rm ipl-backend-test                         # ipl_core + backend + ml suites
docker build --target test frontend                      # fails if tests or type check fail
```

## Image tags and Docker Hub

Every image is tagged with the **12-character Git commit SHA** (immutable; what deployments use).
`latest` is an optional convenience pointer, never used to deploy. `/version` reports the full commit,
the build time and the model version actually loaded.

```bash
scripts/build-images.sh                                        # ipl-backend:<sha12>, ipl-frontend:<sha12>
docker login                                                   # once, with a Docker Hub access token
IMAGE_NAMESPACE=<docker-hub-namespace> TAG_LATEST=1 PUSH=1 scripts/build-images.sh
```

The script refuses to build from uncommitted changes (a SHA tag must identify committed code) and to
push without a namespace. To run pushed images with Compose:
`IMAGE_TAG=<sha12> BACKEND_IMAGE=<ns>/ipl-backend FRONTEND_IMAGE=<ns>/ipl-frontend docker compose up -d`.
