# Kubernetes deployment with Ansible

The application runs in the `ipl` namespace of Docker Desktop Kubernetes (context `docker-desktop`),
deployed by Ansible from WSL. The browser reaches only the frontend.

```
browser ──► localhost:8090 ──► Service ipl-frontend (LoadBalancer) ──► 2 × Nginx pods
                                                                          │ /api, /health, /version
                                                                          ▼
                               Service ipl-backend (ClusterIP :8000) ──► 1–5 × FastAPI pods
                                                                          ▲ SIMULATION_SECRET   ▲ replicas
                               Secret ipl-simulation ─────────────────────┘                     │
                               HorizontalPodAutoscaler ipl-backend (CPU, Metrics Server) ───────┘
```

| | Backend `ipl-backend` | Frontend `ipl-frontend` |
|---|---|---|
| Image | `sidgoswami725/ipl-backend:<sha12>` | `sidgoswami725/ipl-frontend:<sha12>` |
| Replicas | 1–5, set by the HPA ([Autoscaling](#autoscaling)) | 2 |
| Service | ClusterIP `ipl-backend:8000` (internal) | LoadBalancer, `localhost:8090` |
| Startup probe | `GET /health`, every 2 s, up to 90 s (model + data loading) | – |
| Readiness probe | `GET /health` (200 only with model and data loaded) | `GET /` (Nginx itself, independent of the backend) |
| Liveness probe | `GET /version` (process answers; a data problem is not a restart loop) | `GET /` |
| CPU request / limit | 250m / 1 | 50m / 250m |
| Memory request / limit | 320Mi / 512Mi (measured ~265 MiB per pod) | 32Mi / 64Mi (measured ~10 MiB) |
| Writable paths (root filesystem read-only) | `/tmp` | `/tmp`, `/etc/nginx/conf.d` (config rendered at start) |
| User | 10001 | 101 |

Both Deployments: `RollingUpdate` with `maxSurge: 1`, `maxUnavailable: 0`, `minReadySeconds: 5`,
`progressDeadlineSeconds: 120`, a 5 s `preStop` sleep (the pod leaves the Service before it stops),
30 s grace period, revision history 10. The namespace enforces Pod Security Admission `restricted`
(non-root, no privilege escalation, no capabilities, RuntimeDefault seccomp).

## Files

| Path | Purpose |
|---|---|
| `k8s/namespace.yaml.j2`, `k8s/backend/*.j2`, `k8s/frontend/*.j2` | Manifest templates |
| `ansible/inventory/group_vars/all.yml` | All settings (no secrets) |
| `ansible/playbooks/deploy.yml` | Deploy with verification and automatic rollback |
| `ansible/playbooks/verify-deployment.yml` | Read-only check of what is running |
| `ansible/roles/k8s_preflight` | Read-only checks: Python client, context, nodes, images, secret |
| `ansible/roles/k8s_namespace`, `k8s_secret`, `app_deploy` | Apply namespace, Secret, one component |
| `ansible/roles/rollout_verify` | Wait for a rollout; check image, readiness, `/health`, `/version` |
| `ansible/roles/smoke_test` | End-to-end checks through `localhost:8090` |
| `ansible/roles/rollback` | Record revisions before a deployment; roll back on failure |
| `scripts/rollout_probe.py` | Measures availability during a rolling update |
| `k8s/backend/hpa.yaml.j2` | HorizontalPodAutoscaler for the backend |
| `scripts/hpa_load.py`, `scripts/hpa_watch.sh` | CPU load and a read-only recorder for the autoscaling demonstration |
| `k8s/logging/`, `ansible/playbooks/logging.yml` | Elasticsearch, Kibana, Logstash and Filebeat in namespace `logging`, deployed in stages; Filebeat reads `ipl` logs through the API ([logging.md](logging.md)) |

## Prerequisites (once)

- Docker Desktop with Kubernetes enabled; `kubectl config current-context` is `docker-desktop` in WSL.
- WSL (root): virtualenv `/root/.venvs/spe-ansible` with Ansible core 2.17, `kubernetes.core` and the
  Python `kubernetes` client. Always call its `ansible-playbook` by full path with `ANSIBLE_CONFIG` set.
- Images for the commit to deploy (default `image_source: local`):
  `IMAGE_NAMESPACE=sidgoswami725 scripts/build-images.sh` (tags both images with the 12-character SHA).
  Docker Desktop Kubernetes uses the same Docker engine, so the pods use these local images directly
  (`imagePullPolicy: Never`: a missing image fails immediately instead of trying Docker Hub).
- The secret, in a root-only file in WSL (never in the repository):

  ```bash
  install -d -m 700 /root/.config/ipl
  (umask 077; python3 -c "import secrets,sys; sys.stdout.write(secrets.token_urlsafe(48))" \
     > /root/.config/ipl/simulation_secret)
  ```

## Deploy

From WSL as root, in the repository:

```bash
export ANSIBLE_CONFIG=ansible/ansible.cfg
AP=/root/.venvs/spe-ansible/bin/ansible-playbook

$AP ansible/playbooks/deploy.yml -e app_image_tag=<sha12> --check --diff   # dry run, nothing applied
$AP ansible/playbooks/deploy.yml -e app_image_tag=<sha12>                  # deploy
$AP ansible/playbooks/verify-deployment.yml -e app_image_tag=<sha12>       # read-only check
```

Optional: `-e app_build_number=<n>` (shown in `kubectl rollout history`), `-e image_source=registry`
(images from Docker Hub: preflight checks the public Docker Hub API, pods use `IfNotPresent`).
Jenkins runs this playbook for every push to `main` with `image_source=registry` ([jenkins.md](jenkins.md)).

`deploy.yml` runs, in order:

1. **Preflight** (read-only, fails before any change): Kubernetes client, active context, nodes Ready,
   both images present for the tag (local: `docker image inspect`, amd64, OCI revision label = the commit;
   registry: published on Docker Hub), `SIMULATION_SECRET` present, private and at least 32 characters.
2. Namespace, then the Secret.
3. **Record** the current revision and image of each Deployment (the rollback target).
4. Backend: apply (Service, Deployment, then the HorizontalPodAutoscaler), wait for the rollout, verify
   (image on every pod, all Ready, `/health` ok, `/version` reports the commit on every sample).
   Frontend: apply, wait, verify (`GET /` serves the app).
5. **Smoke test** through `http://localhost:8090`: the React app and its script bundle; `/health` (model and
   1,115 matches loaded); `/version` (the commit and, when Jenkins passes `smoke_expected_model_version`, the champion model
   version from `models/champion.json`); Historical Replay (1,115 matches, 2008–2025 only, a full
   replay, a prediction; the 2026 match is not served); Simulated Live (70 matches, pinned data checksum,
   start / advance / advance / state); **cross-replica**: a session started on one backend pod is continued
   on the other (proves every replica has the same secret). Skipped when fewer than 2 backend pods are
   Ready, which is the usual idle state with the autoscaler (minimum 1).
6. On any failure in steps 4–5: **automatic rollback** (below), then the run fails.

A second run with the same inputs changes nothing (no new revision).

## Automatic rollback

If a rollout stalls (Kubernetes `ProgressDeadlineExceeded` after 120 s without progress), a verification
fails or the smoke test fails, `deploy.yml` rolls back **every component whose revision changed in this run**
to the revision recorded in step 3 (`kubectl rollout undo --to-revision=<recorded>`), waits for that rollout,
verifies that the recorded image is serving (`/health`, `/version` commit, all pods Ready), and then **fails
the run** with `DEPLOYMENT FAILED (...) || ROLLED BACK, previous version verified: ...`, or
`ROLLBACK INCOMPLETE - manual action needed` if the rollback itself could not be verified. With
`maxUnavailable: 0`, the previous pods keep serving throughout.

Not covered by the rollback:

- The Secret is not versioned: a run that changed the secret and then failed leaves the new value in place.
- Namespace and Service specs, and Deployment fields outside the pod template (for example
  `progressDeadlineSeconds`), are not reverted; a component that did not exist before the run is left in place.
- The restored version is verified with the rollout checks, not the full smoke test (an older version may not
  have the same API).

Kubernetes renumbers a restored revision (revision 11 restored becomes revision 13); `kubectl rollout history`
shows the change cause of each.

## Secret handling

- Source, in order: the `SIMULATION_SECRET` environment variable of `ansible-playbook` (for Jenkins
  credentials binding), else `/root/.config/ipl/simulation_secret` (must be mode 0600 or 0400).
- Every Ansible task that touches the value has `no_log`; logs show only the source and length.
- Stored in Secret `ipl-simulation`, key `SIMULATION_SECRET`, created without client-side apply so the value
  is not copied into a `last-applied-configuration` annotation. Pods read it with `secretKeyRef`.
- The backend pod template carries `ipl-win-predictor/simulation-secret-sha256` (a hash, not the value):
  changing the secret rolls the backend, so all replicas always share one secret. Rotating the secret
  invalidates open Simulated Live sessions.
- **Vault:** with `SECRETS_FROM=vault`, Jenkins reads `SIMULATION_SECRET` from HashiCorp Vault
  (`secret/ipl/app/simulation`, [vault.md](vault.md)) and passes it to `deploy.yml` in the same environment
  variable, so this Secret and the Deployments do not change. Vault itself runs in development mode in its
  own namespace `vault` (ClusterIP only, `ansible/playbooks/vault.yml`). Letting Vault own this Secret
  directly (Vault Secrets Operator or External Secrets) remains a possible later step.

## Zero-downtime check

```bash
python3 scripts/rollout_probe.py --duration 120          # GET localhost:8090/version every 0.1 s
```

Run it while deploying; the result line must read `ZERO FAILED REQUESTS`.

## Autoscaling

The backend Deployment is scaled by a HorizontalPodAutoscaler (`autoscaling/v2`, `k8s/backend/hpa.yaml.j2`),
applied by `deploy.yml` right after the backend Deployment. Settings in `ansible/inventory/group_vars/all.yml`:

| Setting | Value |
|---|---|
| `backend_hpa_enabled` | `true` |
| `backend_hpa_min_replicas` / `backend_hpa_max_replicas` | 1 / 5 |
| `backend_hpa_cpu_target_percent` | 50 (% of the CPU request) |

- **Metric:** average CPU usage of the backend pods, from Metrics Server (`metrics-server` in `kube-system`,
  installed with Docker Desktop), as a percentage of the pod CPU request. With a request of 250m, the target
  is about 125m per pod. The HPA computes `desired = ceil(current replicas × current % / 50 %)`, between 1 and 5.
- **CPU request and limit unchanged (250m / 1):** the request is the basis of the percentage and the limit
  caps a pod at one core. The backend runs one uvicorn worker per pod (scale with replicas, not workers), so a
  single pod cannot use more than about one core anyway; above the target, more pods add capacity. Five pods
  request 1250m of the node's 8 CPUs.
- **Timing:** Kubernetes defaults. Scale-up as soon as the average is above the target (metrics refresh
  about every 15 s, new pods need up to ~30 s to load the model and become Ready). Scale-down only after the
  usage has stayed low for 5 minutes (stabilisation window), so short pauses in load do not remove pods.
- **No replicas field:** with the HPA enabled the Deployment manifest has no `replicas` field. Otherwise every
  `deploy.yml` run would reset the replica count to a fixed value and fight the HPA. The first deploy after
  enabling the HPA removes the field; Kubernetes then sets the Deployment to 1 replica once (an extra pod
  is terminated, with the usual `preStop` drain) and the HPA takes over from there.
- **Rollouts:** `rollout_verify` waits for the replica count the HPA has set at that moment; a rolling
  update keeps the HPA's count (`maxSurge: 1`, `maxUnavailable: 0`).
- **Disable:** `-e backend_hpa_enabled=false` (or change `all.yml`) restores the fixed `backend_replicas: 2`;
  the HPA object is not deleted automatically: `kubectl -n ipl delete hpa ipl-backend`.

Status:

```bash
kubectl -n ipl get hpa ipl-backend                     # current / target CPU, replicas
kubectl -n ipl describe hpa ipl-backend                # conditions and scaling events
kubectl -n ipl top pods -l app.kubernetes.io/name=ipl-backend
```

### Demonstration: scale-up under load, scale-down afterwards

Sending requests does not necessarily create CPU load, so the demonstration checks the measured CPU, not
the request count. `scripts/hpa_load.py` calls `GET /api/matches/{id}/replay` through `localhost:8090`; this
endpoint is not cached and computes a prediction for every ball of the chase, so it costs backend CPU. It
also checks `/health` every second and reports any failure.

```bash
# terminal 1: record HPA, Deployment and pod CPU every 15 s
bash scripts/hpa_watch.sh 0 15 | tee hpa-watch.log
# terminal 2: load for 4 minutes, then nothing
python3 scripts/hpa_load.py --duration 240 --concurrency 8
```

Expected course: CPU above 50% → replicas increase (up to 5) → several pods Ready → load stops → CPU falls
→ after about 5 minutes replicas return to 1. `hpa_load.py` must end with 0 failed requests and 0 failed health
checks. Stop `hpa_watch.sh` with Ctrl+C afterwards; neither script leaves anything running in the cluster.

### Test results (2026-12-13)

Docker Desktop Kubernetes v1.36.1 (one node, 8 CPUs), images `3cc4279c81a3`, HPA 1–5 replicas at 50% CPU.

- **Enabling the HPA** (`deploy.yml`, same image and inputs as the running version): no pod was recreated
  (revision unchanged); the backend went from 2 replicas to 1 as described above. `rollout_probe.py` on
  `/health` during the deploy: 649 requests, 0 failed. Smoke test passed (cross-replica check skipped, 1 pod).
- **Load:** `hpa_load.py --duration 240 --concurrency 6`, recorded with `hpa_watch.sh` every 10 s.

| | Observed |
|---|---|
| Before | 1 pod, HPA `cpu: 1%/50%` |
| CPU under load | The single pod reached 1000m (its limit, 400% of the request); with 5 pods each used ~550–650m (HPA ~235%) |
| Scale-up | 1 → 4 requested 39 s after the load started, 4 pods Ready after ~66 s; 4 → 5 requested at 99 s, 5 Ready after ~133 s |
| Throughput | ~40 replays/s (p50 ~110 ms) on 1 pod → ~115/s (p50 ~38 ms) on 5 pods |
| Scale-down | CPU back to ~3m within 25 s of the end of the load; 5 → 1 4 min 39 s after the load ended (default 5-minute stabilisation window), extra pods gone after ~5 min |
| Replay requests | 21,966 successful, 0 failed |
| Health checks (`/health`, every second) | 229 successful, 0 failed (slowest 1.6 s) |
| Pod restarts | None; the original pod was the one kept |

- **Transient `Unauthorized` warnings:** four one-off warning events from kube-controller-manager
  (HPA `FailedGetScale`, ReplicaSet `FailedCreate`, Endpoints/EndpointSlice update failures, the last three at
  the moment of the scale-up). The API server log gives the reason as `service account token has expired`.
  The Windows PC had resumed from Modern Standby (about 2 hours) 51 s before the first one: the controllers'
  short-lived tokens had expired while the cluster was suspended, and each controller's first request after
  resuming was rejected. Every retry succeeded (pods were created and received traffic, no request failed),
  and none recurred. No action needed; to avoid the warnings in a demo, wait a minute after the PC resumes
  before scaling or deploying.

## Deliberate failure tests

```bash
# new backend pods never become Ready -> ProgressDeadlineExceeded -> rollback
$AP ansible/playbooks/deploy.yml -e app_image_tag=<sha12> -e backend_readiness_path=/does-not-exist
# rollout succeeds and /health is ok, but Simulated Live is broken -> smoke test fails -> rollback
$AP ansible/playbooks/deploy.yml -e app_image_tag=<sha12> \
  -e backend_simulated_live_dataset_sha256=sha256:0000000000000000000000000000000000000000000000000000000000000000
```

Both must end with `ROLLED BACK, previous version verified`, a failed run, and the previous pods still serving.

## Known limitations

- The backend's legacy step-by-step replay endpoints (`/api/matches/{id}/replay/start|next|state`) keep
  their position in process memory (backend/README.md). With more than one replica, consecutive requests can
  reach different pods and see inconsistent state. The frontend does not use them (it uses the stateless
  `GET /api/matches/{id}/replay` timeline); Simulated Live is stateless and works across replicas.
- One node: replicas protect against pod failures and allow rolling updates, not node failures.
- At the HPA minimum (1 backend pod), a failure of that pod makes the API unavailable until it restarts, and
  the smoke test's cross-replica check is skipped. `-e backend_hpa_min_replicas=2` trades idle resources for
  both.
- When running commands through `wsl.exe` from Windows, put them in a script file: `wsl.exe` passes the command
  through a shell that expands `$variables` before `bash -c` sees them.
