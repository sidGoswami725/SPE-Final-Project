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

The quality gate only verifies what is committed: training a candidate and promoting it happen on the ML
machine (`ml/README.md`, "Quality gate and model promotion"); a promotion reaches the cluster as a normal
commit to `main`. Gate exit codes: 0 passed, 1 failed, 2 error (invalid set or bundle).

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
