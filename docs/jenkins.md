# Jenkins CI/CD

Every push to `main` is tested, built into two images tagged with the commit SHA, published to Docker Hub
and deployed to the `ipl` namespace of Docker Desktop Kubernetes by the existing Ansible playbook, which
also verifies the rollout, runs the smoke tests and rolls back on failure ([kubernetes.md](kubernetes.md)).

```
GitHub push ─► Jenkins controller (Windows service, port 8081) ─► agent wsl2-agent (WSL2 Ubuntu, root)
                                                                     ├─ docker  (Docker Desktop engine)
                                                                     ├─ kubectl (context docker-desktop)
                                                                     └─ ansible (/root/.venvs/spe-ansible)
```

The controller only schedules. All steps run on the agent, which uses the same Docker engine as Docker
Desktop Kubernetes.

## Pipeline (`Jenkinsfile`)

| Stage | What it does | On failure |
|---|---|---|
| Checkout | Fetches `main` with the agent's Linux git (the controller's Git tool is `git.exe`), cleans the workspace, records the full commit SHA and the image tag (its first 12 characters) | stop |
| Test: Backend tests | `docker build -f backend/Dockerfile --target test .` then runs the image: pytest for `ipl_core`, `backend`, `ml`; report `.ci/reports/python-junit.xml` | stop: nothing is built or published |
| Test: Frontend tests | `docker build --target build frontend`, then in that image `npm test` (Vitest, with a JUnit report `.ci/reports/frontend-junit.xml`) and `npm run typecheck` | stop: nothing is built or published |
| Quality gate | In the backend test image: `python ml/quality_gate.py --check-champion`. The champion named by `models/champion.json` must load and pass the gate that admitted it, on the frozen 2023 set `data/eval/validation-v1` (re-compared with `previous` for a compare-mode promotion; first-model rule otherwise). Report `.ci/reports/quality-gate.json` (archived). Read-only | stop: nothing is built, published or deployed; the running champion keeps serving |
| Build images | `scripts/build-images.sh` with `IMAGE_NAMESPACE=sidgoswami725` (runtime targets, SHA tag only, refuses a dirty tree); checks that both images carry `org.opencontainers.image.revision` = the commit | stop |
| Publish to Docker Hub | Logs in with the Docker Hub user and token (`dockerhub-credentials`, or Vault with `SECRETS_FROM=vault`; token on stdin, per-build Docker config). For each image: tag not on Docker Hub → push; tag already there → **not overwritten**: pulled and its revision label checked. Records the digests in `.ci/image-digests.txt` (archived) | stop: nothing is deployed |
| Deploy to Kubernetes | Checks that `SIMULATION_SECRET` (`ipl-simulation-secret`, or Vault) is the secret the running backend uses (hash comparison, prints only match/differs), then `ansible-playbook ansible/playbooks/deploy.yml -e app_image_tag=<sha12> -e app_build_number=<build> -e image_source=registry -e smoke_expected_model_version=<version in models/champion.json>` (the smoke test then requires `/version` to report that champion) | Ansible rolls back to the previous version, verifies it and fails, so the build fails |

The quality gate only verifies what is committed. This pipeline never trains or promotes. A candidate is
trained on the ML machine or by the separate, manually started job `ipl-ml-retrain`
([Retraining job](#retraining-job-ipl-ml-retrain)). A promotion is a human step and reaches the cluster as
a normal reviewed commit to `main`. Gate exit codes: 0 passed, 1 failed, 2 error (invalid set or bundle).

Both test stages publish JUnit results ("Test Result" in the build). `post` always deletes the Docker
login (per-build config) and the two test images, and archives the digest file. Images are never tagged
or pushed as `latest`.

Traceability: build name `#<n> <sha12>`; `.ci/image-digests.txt` (`docker.io/sidgoswami725/ipl-backend:<sha12>@sha256:…`);
`kubectl -n ipl rollout history deployment/ipl-backend` shows `Jenkins build #<n>, commit <sha12>`;
`GET /version` on the running app reports the commit.

## Job configuration (`ipl-win-predictor`)

Pipeline job, *Definition: Pipeline script from SCM*:

| Field | Value |
|---|---|
| SCM | Git, `https://github.com/sidGoswami725/SPE-Final-Project` (public, no credentials) |
| Branch Specifier | `*/main` |
| Script Path | `Jenkinsfile` |
| Lightweight checkout | off |
| Build Triggers | *GitHub hook trigger for GITScm polling* (also set by `triggers { githubPush() }`) |
| Parameters | `SECRETS_FROM` (`jenkins` default, `vault`), defined by the `Jenkinsfile`; *Build with Parameters* appears after the first build with it |

## Retraining job (`ipl-ml-retrain`)

Between seasons, a second, **manually started** job trains one candidate model and runs the unchanged
quality gate on it ([contracts.md](contracts.md) section 7, amendment A11; [ml/README.md](../ml/README.md)).
It is defined by `ci/retrain.Jenkinsfile` and runs on the same `wsl2-agent`, outside Docker, because
`ml/train_candidate.py` records the training commit and whether the tree was clean with git, and the test
image has neither git nor `.git`. Python 3.12.16, the champion's training version, and the pinned libraries
of `ipl_core[ml]` are installed by uv under `/root/jenkins-agent/tools/ipl-ml-retrain` (once; later
builds reuse them) and into the build's own `.ci/venv`. Nothing is installed system-wide.

**It never promotes.** It runs `ml/promote.py` only with `--dry-run`. It has no credentials, so it cannot
push to GitHub or Docker Hub. It builds no image, deploys nothing, and leaves `models/` and
`models/champion.json` untouched; a stage checks that they are byte-identical to the checkout.

### Stages

| Stage | What it does | On failure |
|---|---|---|
| Checkout | `GIT_REF` (branch or full SHA) from `REPO_URL`, detached, `git clean -ffdx`; build name `#<n> <sha12>` | stop |
| Verify checkout | Tree clean; config, ML scripts, `data/manifest.yaml` and `models/champion.json` present; records the champion files' SHA-256 | stop |
| Python 3.12.16 | uv-managed Python 3.12.16, `.ci/venv` with `./ipl_core[ml]`; versions in `environment.txt` | stop |
| Build dataset | Recorded snapshot (`data/snapshots/`) → `scripts/prepare_dataset.py` → `ml/build_datasets.py` (`data/processed/states-v2/`). The tracked `ml/reports/dataset-report.md` must come out byte-identical | stop |
| Verify evaluation set | The frozen set named by the config's `eval_set` (`validation-v2` for the 2008–2023 config): `ml/freeze_eval_set.py --name <set> --verify` | stop |
| Train candidate | `ml/train_candidate.py --config <CANDIDATE_CONFIG>`; exactly one staged candidate, whose metadata must record this commit and `code_dirty: false` | stop |
| Quality gate | `ml/promote.py <candidate> --eval-set <set> --dry-run --report gate-report.json`: the unchanged gate (margins, bootstrap, decisions). Then: tree still clean, champion files unchanged, archive collected | see below |

How the gate's exit code sets the build result:

| Gate result (`promote.py` exit) | Build result | Meaning |
|---|---|---|
| `passed (non-inferior)` (0) | SUCCESS | Eligible for a human-reviewed promotion. Nothing was promoted |
| `passed (inconclusive)` (3) | UNSTABLE | Promotion needs explicit human approval (`--accept-inconclusive`) and a reviewed PR |
| `failed (regression)`, `failed (inconclusive)`, `failed (no change)` (1) | FAILURE | Rejected; stop here |
| error (2) | FAILURE | Invalid set or bundle; nothing was decided |

### Archived artifacts (`.ci/retrain/`, every build, also when it fails)

| File | Content |
|---|---|
| `summary.json` | Commit, ref, config, candidate version, window, matches, `model_sha256`, eval set and checksum, gate exit code, outcome, match-weighted metrics of both models, differences with 95% intervals |
| `gate-report.json` | The gate's full report, as written by `ml/promote.py` |
| `gate-exit-code.txt` | `promote.py`'s exit code |
| `candidate/` | The staged bundle (`model.joblib`, `metadata.json`) |
| `checksums.sha256` | SHA-256 of the candidate files, dataset manifest, eval-set manifest, snapshot archive, `champion.json` and gate report |
| `champion-before.sha256` | Champion files at checkout (compared again after the gate) |
| `dataset-manifest.json`, `eval-set-manifest.json`, `eval-set.txt` | Processed-dataset manifest; frozen set used and its manifest |
| `environment.txt` | `uv pip freeze` of the training environment |
| `logs/*.log` | `prepare-dataset`, `build-datasets`, `eval-set-verify`, `train-candidate`, `quality-gate` |

Artifacts of the last 10 builds are kept (`buildDiscarder`).

### Running it

*Build with Parameters* (no webhook, no schedule):

| Parameter | Default | |
|---|---|---|
| `GIT_REF` | `feat/retraining-pipeline` | Branch or full commit SHA; use `main` once the branch is merged |
| `CANDIDATE_CONFIG` | `ml/configs/candidate-lr-2008-2023.yaml` | Or `ml/configs/candidate-lr.yaml` (2008–2022 window, `validation-v1`) |
| `REPO_URL` | `https://github.com/sidGoswami725/SPE-Final-Project.git` | Read-only, public. For an unpushed branch, see below |

The first build also downloads uv and Python 3.12.16 (a few minutes). Builds do not run concurrently.

An unpushed branch can be built from a root-owned bare mirror on the agent. Git refuses to read a
repository under `/mnt/c` that the Windows user owns, and this way the global git configuration stays as
it is. In WSL as root:

```bash
R="/mnt/c/Users/Sid/Documents/SPE - Final - Project-Consolidated"   # the Windows checkout
T=$(mktemp); printf '[safe]\n\tdirectory = %s/.git\n' "$R" > "$T"
GIT_CONFIG_GLOBAL="$T" git clone -q --bare "$R" /root/ipl-retrain-src.git; rm -f "$T"
```

Then set `REPO_URL=/root/ipl-retrain-src.git`. Refresh the mirror with the same `GIT_CONFIG_GLOBAL`
prefix: `git --git-dir=/root/ipl-retrain-src.git fetch -q origin '+refs/heads/*:refs/heads/*'`.

### Job configuration

*New Item > Pipeline*, name `ipl-ml-retrain`, *Definition: Pipeline script from SCM*:

| Field | Value |
|---|---|
| SCM | Git, `https://github.com/sidGoswami725/SPE-Final-Project` (public, no credentials) |
| Branch Specifier | `*/feat/retraining-pipeline` (`*/main` after the merge) |
| Script Path | `ci/retrain.Jenkinsfile` |
| Lightweight checkout | on (the job does its own checkout of `GIT_REF`) |
| Build Triggers | none |

Before the branch is on GitHub, *Definition: Pipeline script* with the contents of
`ci/retrain.Jenkinsfile` pasted in does the same. The first build of a new job only registers the
parameters: Jenkins does not pass them to its shell steps yet, so it fails at Checkout with
`REPO_URL: unbound variable`. Every later build is started with *Build with Parameters*.

### After a successful build: human-reviewed promotion

Jenkins stops at the gate. To promote, on the ML machine (or the agent), from a clean checkout of the
same commit:

1. Review `summary.json` and `gate-report.json` (outcome, both models' metrics, intervals, the A11
   limitations).
2. Copy the archived `candidate/` into `ml/outputs/candidates/<version>/` and check the files against
   `checksums.sha256`.
3. `python ml/promote.py ml/outputs/candidates/<version> --eval-set validation-v2`, adding
   `--accept-inconclusive` only for an approved `passed (inconclusive)` result. This writes `models/` and
   `models/champion.json`.
4. Commit the new bundle, `champion.json` and the gate report on a branch, then open a pull request and
   have it reviewed.
5. Merging to `main` starts the normal pipeline: its Quality gate stage re-checks the new champion
   (`--check-champion`) before anything is built or deployed.

### Why it is a separate job

- **No path from a training run to deployment.** The `main` pipeline deploys only committed, reviewed
  models. A training job inside it could put an unreviewed model one step from production.
- **The two jobs need different triggers and resources.** The `main` pipeline runs on every push and must
  stay fast. Retraining runs a few times a season, on demand, and takes minutes of CPU.
- **Neither job changes the other.** The `main` pipeline and its `--check-champion` stage are unchanged.
  The retraining job holds no credentials, while the `main` pipeline keeps the Docker Hub, Vault and
  cluster access it already has.

## Credentials

| ID | Kind | Content |
|---|---|---|
| `dockerhub-credentials` | Username with password | Docker Hub user `sidgoswami725` and an access token with read/write scope |
| `ipl-simulation-secret` | Secret text | `SIMULATION_SECRET`: **the same value as `/root/.config/ipl/simulation_secret`**, which the cluster uses |

Where the pipeline reads them depends on the `SECRETS_FROM` build parameter: `jenkins` (default, the
credentials above) or `vault` (HashiCorp Vault through the AppRole credential below, [vault.md](vault.md)).
Webhook builds use the default.

| ID | Kind | Content |
|---|---|---|
| `vault-approle` | Vault App Role Credential (HashiCorp Vault plugin) | role_id and secret_id of AppRole `jenkins`, path `approle`. Read-only policy on the two secrets, never the root token ([vault.md](vault.md#setup)) |

Keep `dockerhub-credentials` and `ipl-simulation-secret` as the fallback until Vault-mode builds succeed.

Jenkins masks the values in the log in both modes; Ansible tasks that touch the secret run with `no_log`. Jenkins never rotates
the secret: if the credential differs from the running backend's secret, the Deploy stage stops before
Ansible runs. To rotate it deliberately, use Ansible directly ([kubernetes.md](kubernetes.md#secret-handling)),
then update the credential.

### Create `ipl-simulation-secret` from the WSL file (value never displayed)

Needs a Jenkins API token (Jenkins > your user > Security > API Token > Add new token). In WSL as root:

```bash
install -d -m 700 /root/.config/jenkins
(umask 077; read -rp 'Jenkins user: ' u; read -rsp 'API token: ' t; echo
 printf '%s:%s' "$u" "$t" > /root/.config/jenkins/cli-auth; unset t)
J="http://$(ip route show default | awk '{print $3; exit}'):8081/"
curl -fsS -o /root/jenkins-agent/jenkins-cli.jar "${J}jnlpJars/jenkins-cli.jar"
python3 -c 'import sys, html
s = open("/root/.config/ipl/simulation_secret").read()
sys.stdout.write("<org.jenkinsci.plugins.plaincredentials.impl.StringCredentialsImpl><scope>GLOBAL</scope>"
  "<id>ipl-simulation-secret</id><description>SIMULATION_SECRET (same value as the cluster)</description>"
  "<secret>" + html.escape(s) + "</secret></org.jenkinsci.plugins.plaincredentials.impl.StringCredentialsImpl>")' \
| java -jar /root/jenkins-agent/jenkins-cli.jar -s "$J" -auth @/root/.config/jenkins/cli-auth \
    create-credentials-by-xml system::system::jenkins _
rm -f /root/.config/jenkins/cli-auth      # then revoke the API token in Jenkins
```

The value goes from the file through a pipe into Jenkins, which stores it encrypted. Alternative without
an API token: `clip.exe < /root/.config/ipl/simulation_secret` (copies it to the Windows clipboard without
showing it), paste it into *Manage Jenkins > Credentials > System > Global > Add Credentials > Secret text*
with ID `ipl-simulation-secret`, then clear the clipboard, including Windows clipboard history (Win+V).
The first build confirms the value: the Deploy stage prints `SIMULATION_SECRET (from jenkins) matches the
secret the running backend uses`.

## Docker Hub

Both repositories, `sidgoswami725/ipl-backend` and `sidgoswami725/ipl-frontend`, must be **public**:
`deploy.yml` checks the tags through the public Docker Hub API before changing anything. A push to a
repository that does not exist creates it with the account's default visibility, so create
`ipl-frontend` as public on hub.docker.com before the first build (or make it public after).

## Starting Jenkins and the agent

1. Docker Desktop running with Kubernetes; in WSL `kubectl get nodes` shows `docker-desktop Ready`.
2. Controller (PowerShell as administrator): `Start-Service Jenkins`; open `http://localhost:8081`.
3. Agent secret, once (Jenkins > Manage Jenkins > Nodes > wsl2-agent shows it). In WSL as root:

   ```bash
   install -d -m 700 /root/.config/jenkins
   (umask 077; read -rsp 'Agent secret: ' s; echo; printf '%s' "$s" > /root/.config/jenkins/wsl2-agent.secret; unset s)
   ```

4. Agent, in a WSL terminal that stays open:

   ```bash
   wsl -d Ubuntu-22.04 -u root          # from Windows
   bash "/mnt/c/Users/Sid/Documents/SPE - Final - Project/scripts/jenkins-agent.sh"
   ```

   It connects over WebSocket to `http://<WSL default gateway>:8081/` (the Windows host as seen from
   WSL; no ngrok needed) and refuses to start unless the secret file is root-owned with mode 0600/0400.
   `REFRESH_AGENT_JAR=1` downloads a matching `agent.jar` after a Jenkins upgrade.
5. *Manage Jenkins > Nodes*: `wsl2-agent` is online.
6. Vault, only for `SECRETS_FROM=vault` builds ([vault.md](vault.md)). Vault runs in development mode, so a
   Docker Desktop or Windows restart empties it. In WSL as root, from the repository root:

   ```bash
   bash scripts/vault-port-forward.sh       # separate terminal that stays open (127.0.0.1:8200 only)
   export ANSIBLE_CONFIG=ansible/ansible.cfg; P=/root/.venvs/spe-ansible/bin/ansible-playbook
   $P ansible/playbooks/vault.yml --tags configure
   ( read -rsp 'Docker Hub access token: ' DOCKERHUB_TOKEN; echo; export DOCKERHUB_TOKEN
     $P ansible/playbooks/vault.yml --tags seed )
   $P ansible/playbooks/vault.yml --tags verify   # must end with VAULT VERIFY PASSED
   ```

   If `kubectl -n vault get pods` shows the same pod as before (no restart), Vault kept its data and
   only the port-forward needs starting; `verify` tells you which case applies. Until Vault is
   reseeded, use `SECRETS_FROM=jenkins`.

The GitHub webhook (`<public Jenkins URL>/github-webhook/`, content type `application/json`, push events)
needs a public URL for Jenkins (ngrok). Without it, start builds with *Build Now*.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Agent: connection refused or timeout | Jenkins not running, or the Windows firewall blocks `java.exe` on the WSL network. Check from WSL: `curl -sI http://$(ip route show default \| awk '{print $3}'):8081/login` |
| `ERROR: uncommitted changes` in Build images | The workspace is dirty. Pipeline output must stay under `.ci/` (ignored); checkout runs `git clean -ffdx` |
| `PREFLIGHT FAILED: ... is not published on Docker Hub for linux/amd64 (HTTP 404)` | A repository is private or the push failed; make both repositories public |
| `exists but is not public` in Publish | Same: the tag is there but the public API cannot see it |
| `SIMULATION_SECRET (from jenkins) differs from the secret the running backend uses` | The credential holds a different value; recreate it from the WSL file (above). `(from vault)`: reseed Vault ([vault.md](vault.md#after-a-vault-restart)) |
| `SECRETS_FROM=vault` build fails in `withVault` | Vault not running, not reseeded after a restart, or the port-forward is down ([vault.md](vault.md#troubleshooting)); use `SECRETS_FROM=jenkins` meanwhile |
| `DEPLOYMENT FAILED (...) \|\| ROLLED BACK, previous version verified` | The new version failed rollout or smoke checks; the previous version is serving. See the Ansible output above that line |
| `ROLLBACK INCOMPLETE - manual action needed` | See [kubernetes.md](kubernetes.md#automatic-rollback) |
| `Credentials ... could not be found` | Create the credential with exactly the ID in the table |
| Build stuck at "Waiting for next available executor" | Agent offline: start it (step 4) |

Aborting a build during *Deploy to Kubernetes* stops Ansible, so its automatic rollback does not run.
The previous pods keep serving (`maxUnavailable: 0`); finish by re-running the build, or roll back by hand
(`kubectl -n ipl rollout undo deployment/<name>`) and check with `verify-deployment.yml`.
