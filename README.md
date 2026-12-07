# IPL Live Win Predictor

**An automated MLOps platform for real-time cricket analytics** — CSE 816 Software Production Engineering final project.

The application predicts the chasing team's probability of winning an IPL match, ball by ball, and shows how that
probability evolves through the second innings. Around it sits a complete DevOps/MLOps pipeline: version control,
CI/CD, containerisation, configuration management, orchestration with autoscaling, centralised logging and
secrets management.

> **Data sources.** Historical ball-by-ball data comes from [Cricsheet](https://cricsheet.org/series/ipl/).
> The application's "live" feed is a **clearly labelled simulated feed** that replays Cricsheet matches delivery by
> delivery; historical replay is also supported. The ingestion layer is pluggable so a real cricket API can be added later.

---

## Architecture (planned)

```
                 ┌────────────────────────── Training (remote Linux PC, manual + scripted) ─────────────────────────┐
 Cricsheet  ──►  │ download (manifest + checksum) ─► parse ─► ipl_core features ─► train LR / XGBoost ─► evaluate   │
                 └──────────────────────────────────────────────┬───────────────────────────────────────────────────┘
                                                                │ model bundle (model + metadata) via Pull Request
                                                                ▼
 GitHub ──webhook──► Jenkins ─► tests ─► model quality gate ─► docker build ─► Docker Hub ─► Ansible ─► Kubernetes
                                                                                                         │
                              ┌──────────────────────────────────────────────────────────────────────────┘
                              ▼
   simulator (1 replica) ──► Redis ──► api (FastAPI, HPA-scaled) ──► frontend (React, nginx) ──► browser
                                           │
                     pod logs ─► Filebeat ─► Logstash ─► Elasticsearch ─► Kibana        Vault ─► secrets
```

## Technology stack

| Concern | Tool |
|---|---|
| Version control | Git, GitHub (feature branches + pull requests) |
| CI/CD | Jenkins pipeline, GitHub hook trigger for GITScm polling |
| Containers | Docker, Docker Compose, Docker Hub |
| Configuration management | Ansible playbooks with roles |
| Orchestration & scaling | Kubernetes, rolling updates, Horizontal Pod Autoscaler |
| Logging & monitoring | Elasticsearch, Logstash, Kibana (+ Filebeat) |
| Secrets | HashiCorp Vault |
| ML | Python 3.11, pandas, scikit-learn (Logistic Regression), XGBoost |
| Backend | FastAPI |
| Frontend | React + Vite |

## Repository layout

| Path | Purpose |
|---|---|
| `ipl_core/` | Shared Python package: Cricsheet parsing and feature engineering. Used by **both** training and the backend so features are computed identically. |
| `ml/` | Training and evaluation scripts (run on the training machine) and their tests. |
| `backend/` | FastAPI service (prediction API and match simulator). |
| `frontend/` | React + Vite dashboard. |
| `data/` | Dataset manifest, small test fixtures and the frozen evaluation set. Raw data is **not** committed. |
| `models/` | Versioned model bundles (model file + metadata JSON). |
| `ansible/` | Inventory, playbooks and roles that deploy to Kubernetes. |
| `k8s/` | Kubernetes manifest templates. |
| `scripts/` | Helper scripts (e.g. dataset download). |
| `docs/` | Proposal, architecture notes and report material. |

## Implementation status

Status is updated as each component actually works end-to-end — a config file existing does not count as done.

| Component | Status |
|---|---|
| Repository and collaboration workflow | In progress |
| Jenkins pipeline + GitHub webhook | Not started |
| Docker images + Docker Compose + Docker Hub | Not started |
| Ansible roles + Kubernetes deployment | Not started |
| Rolling updates, rollback, HPA | Not started |
| Data pipeline + feature engineering | Not started |
| Model training + quality gate | Not started |
| Simulator, API, live updates | Not started |
| React dashboard | Not started |
| HashiCorp Vault | Not started |
| ELK + Kibana dashboards | Not started |

## Getting started

See [CONTRIBUTING.md](CONTRIBUTING.md) for the branch/PR workflow, machine roles and rules on secrets.
Setup instructions for each component will be added as it is implemented.

## Team

| Name | GitHub |
|---|---|
| Siddharth Goswami | [@sidGoswami725](https://github.com/sidGoswami725) |
| Nishant Khatri | [@nishant-khatri17](https://github.com/nishant-khatri17) |
