# Kubernetes deployment with Ansible

The application runs in the `ipl` namespace of Docker Desktop Kubernetes (context `docker-desktop`),
deployed by Ansible from WSL. The browser reaches only the frontend.

```
browser ──► localhost:8090 ──► Service ipl-frontend (LoadBalancer) ──► 2 × Nginx pods
                                                                          │ /api, /health, /version
                                                                          ▼
                               Service ipl-backend (ClusterIP :8000) ──► 2 × FastAPI pods
                                                                          ▲ SIMULATION_SECRET
                               Secret ipl-simulation ─────────────────────┘
```

| | Backend `ipl-backend` | Frontend `ipl-frontend` |
|---|---|---|
| Image | `sidgoswami725/ipl-backend:<sha12>` | `sidgoswami725/ipl-frontend:<sha12>` |
| Replicas | 2 | 2 |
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
4. Backend: apply, wait for the rollout, verify (image on every pod, all Ready, `/health` ok,
   `/version` reports the commit on every sample). Frontend: apply, wait, verify (`GET /` serves the app).
5. **Smoke test** through `http://localhost:8090`: the React app and its script bundle; `/health` (model and
   1,115 matches loaded); `/version` (the commit and, when Jenkins passes `smoke_expected_model_version`, the champion model
   version from `models/champion.json`); Historical Replay (1,115 matches, 2008–2025 only, a full
   replay, a prediction; the 2026 match is not served); Simulated Live (70 matches, pinned data checksum,
   start / advance / advance / state); **cross-replica**: a session started on one backend pod is continued
   on the other (proves every replica has the same secret).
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
- When running commands through `wsl.exe` from Windows, put them in a script file: `wsl.exe` passes the command
  through a shell that expands `$variables` before `bash -c` sees them.
