# IPL Live Win Predictor

**An automated MLOps platform for cricket win prediction**: CSE 816 Software Production Engineering final project.

The application predicts the chasing team's probability of winning an IPL match, delivery by delivery, and
shows how that probability evolves through the second innings. Around it is a DevOps/MLOps pipeline: version
control, CI/CD with an automated model quality gate, containers, configuration management with Ansible roles,
Kubernetes with autoscaling, centralised logging and secrets management.

> **Live data.** A live cricket feed is not currently active (no live data provider is integrated). The app
> offers two clearly labelled modes instead, both using the same feature engineering and model:
> - **Historical Replay**: every usable 2008–2025 IPL match, delivery by delivery.
> - **Simulated Live**: completed 2026 matches revealed one delivery at a time, as if they were happening now.
>   The UI marks them "not a live feed".
>
> All match data comes from a pinned [Cricsheet](https://cricsheet.org/series/ipl/) snapshot.

---

## Architecture

```
 Offline ML:  Cricsheet snapshot ─► ipl_core features ─► ml/ train + evaluate ─► promote.py (quality gate) ─► models/ ─► PR

 CI/CD:   git push ─► GitHub ─► Jenkins controller (Windows) ─► agent wsl2-agent (WSL2)
            Checkout ─► Tests (pytest, Vitest) ─► Quality gate ─► Build images ─► Docker Hub ─► Ansible deploy.yml
                                                                                                      │
 Kubernetes (Docker Desktop) ◄────────────────────────────────────────────────────────────────────────┘
   namespace ipl      browser ─► localhost:8090 ─► frontend (React, Nginx; 2 pods) ─/api─► backend (FastAPI + model; 1–5 pods, HPA)
   namespace logging  ipl pod logs ─► Filebeat ─► Logstash (sanitises) ─► Elasticsearch ─► Kibana (127.0.0.1:5601)
   namespace vault    Vault ◄── AppRole ── Jenkins (Docker Hub token, simulation secret)
```

- **One shared feature pipeline.** `ipl_core` parses Cricsheet data and computes features for training,
  Historical Replay and Simulated Live alike.
- **Model in the image.** The champion model bundle (`models/`) is baked into the backend image. A model update
  is a normal commit that passes through the same pipeline, rolling update and rollback.
- **Simulated Live has no server-side session state.** Sessions are HMAC-signed cursors, so any backend replica
  can serve any request. The frontend uses REST requests; there are no WebSockets or Server-Sent Events.

## Technology stack

| Concern | Tool |
|---|---|
| Version control | Git, GitHub (feature branches and pull requests) |
| CI/CD | Jenkins declarative pipeline (`Jenkinsfile`), GitHub hook trigger for GITScm polling |
| Containers | Docker (multi-stage builds), Docker Compose, Docker Hub (`sidgoswami725/ipl-backend`, `sidgoswami725/ipl-frontend`) |
| Configuration management | Ansible playbooks with roles |
| Orchestration and scaling | Kubernetes (Docker Desktop), rolling updates, Horizontal Pod Autoscaler |
| Logging and monitoring | Filebeat, Logstash, Elasticsearch, Kibana |
| Secrets | HashiCorp Vault (AppRole for Jenkins) |
| ML | Python 3.12, pandas, scikit-learn (Logistic Regression), XGBoost |
| Backend | FastAPI |
| Frontend | React, TypeScript, Vite; served by Nginx |

## Implementation status

| Component | Status | Details |
|---|---|---|
| Data pipeline and feature engineering | Done: pinned Cricsheet snapshot; legal-ball counting, extras, super overs, DLS targets and no-results handled; team and venue names standardised; matches split chronologically | [ml/README.md](ml/README.md), [ipl_core/README.md](ipl_core/README.md) |
| Model training and evaluation | Done: Logistic Regression champion `20261205-lr-3c091d5c8cc8`; XGBoost evaluated and not selected (no significant improvement); log-loss, Brier score, accuracy and calibration reported | [ml/reports/m4-model-report.md](ml/reports/m4-model-report.md) |
| MLOps quality gate and model promotion | Done: frozen 2023 evaluation set, paired-bootstrap comparison with the champion; a failed gate blocks promotion and deployment. The Jenkins stage passed in build #22 | [ml/README.md](ml/README.md#quality-gate-and-model-promotion-task-5) |
| Backend: prediction API, Historical Replay, Simulated Live | Done | [backend/README.md](backend/README.md) |
| React dashboard with win-probability graph | Done | [frontend/README.md](frontend/README.md) |
| Docker images, Docker Compose, Docker Hub | Done: images tagged with the commit SHA, never `latest` | [docs/docker.md](docs/docker.md) |
| Ansible roles and Kubernetes deployment | Done: startup, readiness and liveness probes; rolling updates with `maxUnavailable: 0`; smoke tests; automatic rollback | [docs/kubernetes.md](docs/kubernetes.md) |
| Jenkins CI/CD pipeline | Done: build #22 (commit `fe09564`, 2026-12-14) ran 783 backend and 143 frontend tests, passed the quality gate, pushed both images and deployed them. Jenkins supports GitHub webhook-triggered builds. A publicly reachable Jenkins endpoint is required for automatic push triggering. | [docs/jenkins.md](docs/jenkins.md) |
| Horizontal Pod Autoscaler | Done: backend scales between 1 and 5 pods at 50% CPU; load test scaled 1 → 5 → 1 (2026-12-13) | [docs/kubernetes.md](docs/kubernetes.md#autoscaling) |
| HashiCorp Vault | Done: Docker Hub token and simulation secret in Vault; Jenkins reads them through AppRole when a build runs with `SECRETS_FROM=vault` (the default is Jenkins credentials); `vault.yml --tags verify` passed (2026-12-14) | [docs/vault.md](docs/vault.md) |
| ELK and Kibana dashboard | Done: structured JSON application logs, collected from the `ipl` namespace only and sanitised before storage; Kibana dashboard with six panels (active model version, predictions over time, latency p50/p95, error rate, activity by team, activity by venue), verified with live data (2026-12-14) | [docs/logging.md](docs/logging.md) |
| Live cricket data feed | Not implemented: Historical Replay and Simulated Live are offered instead (see above) | – |

## CI/CD pipeline

Each build of `main` runs these stages ([Jenkinsfile](Jenkinsfile), [docs/jenkins.md](docs/jenkins.md)):

1. **Checkout** of the pushed commit; the image tag is its 12-character SHA.
2. **Tests**, in parallel: backend (`ipl_core`, `backend`, `ml`; pytest in a Docker test image) and frontend
   (Vitest and type check).
3. **Quality gate:** `ml/quality_gate.py --check-champion`. The committed champion must pass the gate on the
   frozen evaluation set, or nothing is built or deployed.
4. **Build images:** backend and frontend; each image is labelled with the commit.
5. **Publish to Docker Hub:** existing tags are never overwritten.
6. **Deploy to Kubernetes** with `ansible/playbooks/deploy.yml`. It runs preflight checks, a rolling update, rollout
   verification and smoke tests (including that `/version` reports the expected model). If any of these fail,
   it rolls back automatically.

The app's status bar shows the deployed build commit, so after a deployment a page refresh shows the new
version.

## Getting started

### Local run with Docker Compose

```bash
cp .env.example .env      # set SIMULATION_SECRET in .env (generation command in docs/docker.md)
docker compose up --build -d
```

Open <http://localhost:8080>. Details: [docs/docker.md](docs/docker.md).

### Full deployment (Kubernetes, CI/CD, Vault, ELK)

The full deployment was built and tested on Windows 11 with Docker Desktop Kubernetes and WSL2 (Ubuntu 22.04).
Ansible runs in WSL. Follow the guides in this order:

| Step | Guide |
|---|---|
| 1. Deploy the app to Kubernetes with Ansible (app at <http://localhost:8090>) | [docs/kubernetes.md](docs/kubernetes.md) |
| 2. Jenkins job, WSL agent and credentials | [docs/jenkins.md](docs/jenkins.md) |
| 3. Vault (optional source of the pipeline's secrets) | [docs/vault.md](docs/vault.md) |
| 4. ELK stack and Kibana dashboard | [docs/logging.md](docs/logging.md) |

Model training and promotion run outside the deployment pipeline: see [ml/README.md](ml/README.md). A separate,
manually started Jenkins job trains and gates a candidate but never promotes it
([docs/jenkins.md](docs/jenkins.md#retraining-job-ipl-ml-retrain)). API and data contracts are in
[docs/contracts.md](docs/contracts.md).

## Repository layout

| Path | Purpose |
|---|---|
| `ipl_core/` | Shared Python package: Cricsheet parsing, feature engineering, metrics, model bundle loading |
| `ml/` | Dataset building, training, evaluation, quality gate and promotion scripts, with tests and reports |
| `backend/` | FastAPI service: prediction API, Historical Replay, Simulated Live, JSON logging |
| `frontend/` | React dashboard and its Nginx configuration |
| `data/` | Pinned Cricsheet snapshot (`snapshots/`), dataset manifest, frozen evaluation set (`eval/`), test fixtures |
| `models/` | Versioned model bundles and `champion.json` (the deployed model) |
| `ansible/` | Inventory, playbooks and roles: deployment, rollback, smoke tests, Vault, ELK |
| `k8s/` | Kubernetes manifest templates: app, HPA, Vault, logging stack |
| `scripts/` | Dataset preparation, image build, Jenkins agent, port-forwards, rollout and autoscaling test tools |
| `ci/` | Additional Jenkins job: Vault check |
| `docs/` | Component guides, contracts and the [project proposal](docs/project-proposal.pdf) |

## Known limitations

- No live cricket data provider is integrated (see the note at the top).
- Vault runs in development mode: it keeps data in memory, so it must be reseeded after a restart
  ([docs/vault.md](docs/vault.md#after-a-vault-restart)).
- The GitHub webhook needs a public URL for Jenkins (ngrok). Without one, builds are started with
  *Build Now* ([docs/jenkins.md](docs/jenkins.md)).
- The setup targets a single-node local cluster (Docker Desktop), not a production cluster.

## Team

| Name | GitHub |
|---|---|
| Siddharth Goswami | [@sidGoswami725](https://github.com/sidGoswami725) |
| Nishant Khatri | [@nishant-khatri17](https://github.com/nishant-khatri17) |

See [CONTRIBUTING.md](CONTRIBUTING.md) for the branch and pull-request workflow.
