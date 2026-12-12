# HashiCorp Vault (development mode)

Jenkins can read its two pipeline secrets from HashiCorp Vault instead of the Jenkins credential store.
The source is chosen per build with the `SECRETS_FROM` parameter (`jenkins` by default, `vault` after the
setup below is verified). The shell steps, publishing, tagging, quality gate, deployment and rollback are
the same in both modes.

> **Not production-grade.** Vault runs in **development mode**: in-memory storage, always unsealed, plain
> HTTP, one pod. **Every restart of the Vault pod loses all data** (secrets, policy, AppRole). Re-run
> `configure` and `seed` afterwards ([After a Vault restart](#after-a-vault-restart)). A production setup would use
> integrated storage (Raft) with persistent volumes, TLS, real unsealing (auto-unseal), HA and audit
> devices. None of that is in scope here.

## Architecture and secret flow

```
WSL (root)                                             Docker Desktop Kubernetes
 ansible-playbook vault.yml ──root token──┐             namespace vault (PSA restricted)
   reads /root/.config/vault/* (0600)     │              Deployment vault (1 pod, hashicorp/vault:2.2.2, -dev)
   reads /root/.config/ipl/simulation_secret             Service vault: ClusterIP only, port 8200
 scripts/vault-port-forward.sh            ▼                      ▲
   kubectl port-forward 127.0.0.1:8200 ──────────────────────────┘
          ▲ (WSL localhost forwarding: Windows 127.0.0.1 only)
Windows   │
 Jenkins controller (HashiCorp Vault plugin)
   credential vault-approle (role_id + secret_id) ─► AppRole login ─► 20-minute token, policy jenkins-ci
   withVault reads secret/ipl/ci/dockerhub and secret/ipl/app/simulation, masks the values in the log,
   and passes them to the build step on wsl2-agent as DOCKERHUB_USER, DOCKERHUB_TOKEN, SIMULATION_SECRET
```

| Path (KV v2, mount `secret/`) | Keys | Read by Jenkins | Seeded from |
|---|---|---|---|
| `secret/ipl/ci/dockerhub` | `username`, `token` | yes | `username` = `sidgoswami725`; `token` from a hidden prompt (`DOCKERHUB_TOKEN`) |
| `secret/ipl/app/simulation` | `SIMULATION_SECRET` | yes | the existing secret: `/root/.config/ipl/simulation_secret` (or `SIMULATION_SECRET` env var); refused if it differs from the running backend's |
| `secret/ipl/elk/kibana` | (Task 8) | **no** (denied) | reserved, not seeded |

- **Root token:** random, generated once by Ansible into `/root/.config/vault/root-token` (0600) and
  given to the pod via the Kubernetes Secret `vault/vault-dev-root`. Only Ansible on this machine uses it.
  Jenkins never receives it.
- **Jenkins identity:** AppRole `jenkins`. Its `role_id` and `secret_id` are fixed values in
  `/root/.config/vault/jenkins-role-id` and `jenkins-secret-id` (0600). Ansible registers the same values
  again after a Vault restart, so the Jenkins credential does not change. Tokens last 20 minutes (at most
  1 hour). The secret_id and its tokens are accepted only from `127.0.0.1` (through the port-forward), so
  a copy of them is useless from other pods.
- **Policy `jenkins-ci`** ([ansible/roles/vault/files/jenkins-ci.hcl](../ansible/roles/vault/files/jenkins-ci.hcl)):
  `read` on exactly the two paths above. No list, metadata, write, or access to other paths.
- The Kubernetes Secret `ipl/ipl-simulation` is still written by `deploy.yml` from the value Jenkins
  passes in. Vault replaces the Jenkins credential, not the app's Secret.

## Network exposure

On this machine, Docker Desktop publishes `LoadBalancer`/`NodePort` Services through
`com.docker.backend` on **all interfaces** (`0.0.0.0`/`::`). Docker Desktop's Windows firewall rule allows
inbound TCP on any port, from any address, on the Public profile. Such a Service is therefore reachable from
the LAN. The application's existing `localhost:8090` LoadBalancer is exposed in the same way; this task
leaves it unchanged.

So Vault is **not** a LoadBalancer:
- Its Service is `ClusterIP` (not published on the host).
- `scripts/vault-port-forward.sh` runs `kubectl port-forward --address 127.0.0.1` in WSL. WSL's localhost
  forwarding (`wslrelay.exe`) exposes the port on the Windows host on `127.0.0.1` only (verified: no `::1`
  or other listener).
- No firewall rule is added or changed.

Check it before seeding (Windows PowerShell):

```powershell
Get-NetTCPConnection -State Listen -LocalPort 8200 | Select LocalAddress,OwningProcess   # only 127.0.0.1 (wslrelay)
curl.exe -s -o NUL -w "%{http_code}`n" http://127.0.0.1:8200/v1/sys/health             # 200
$lan = (Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias Wi-Fi).IPAddress
curl.exe -s -m 3 -o NUL -w "%{http_code}`n" "http://${lan}:8200/v1/sys/health"         # 000 (connection refused)
```

Optionally, open `http://<that LAN IP>:8200/` from another device on the same network; it must not load.
If 8200 shows any other listen address, stop and do not seed.

## Files

| File | Purpose |
|---|---|
| `k8s/vault/{namespace,service,deployment}.yaml.j2` | Namespace `vault`, ClusterIP Service, one-pod dev-mode Deployment (non-root uid 100, read-only root filesystem, no capabilities, `-dev-no-store-token`) |
| `ansible/playbooks/vault.yml` | Tags `deploy`, `configure`, `seed`, `verify` (no tags = all four, in order) |
| `ansible/roles/vault/` | Defaults (no secrets), tasks per tag, policy `files/jenkins-ci.hcl`. Vault API through the `uri` module (no `hvac`); every task that handles a secret or token has `no_log` |
| `scripts/vault-port-forward.sh` | Localhost-only port-forward, reconnects when the pod is replaced |
| `Jenkinsfile` | `SECRETS_FROM` parameter, helpers `withDockerHubSecrets` / `withSimulationSecret` |
| `ci/vault-check.Jenkinsfile` | Check job: Docker Hub login (no push), secret hash vs. running backend, denied read |

## Setup

All commands are in WSL as root, from the repository root, unless marked Windows.
`P=/root/.venvs/spe-ansible/bin/ansible-playbook; export ANSIBLE_CONFIG=ansible/ansible.cfg`

1. **Deploy** (namespace `vault` only; the `ipl` namespace is not touched):
   `$P ansible/playbooks/vault.yml --tags deploy`
2. **Port-forward**, in a separate window that stays open:
   `bash scripts/vault-port-forward.sh`. From Windows:
   `Start-Process wsl.exe -ArgumentList '-d Ubuntu-22.04 -u root --cd /root -- bash "/mnt/c/Users/Sid/Documents/SPE - Final - Project/scripts/vault-port-forward.sh"' -WindowStyle Minimized`
3. **Exposure check** ([Network exposure](#network-exposure)). Continue only if 8200 listens on loopback only.
4. **Configure** (KV v2, policy, AppRole): `$P ansible/playbooks/vault.yml --tags configure`
5. **Seed.** The Docker Hub access token is typed at a hidden prompt and exists only in this subshell's
   environment. Use the existing access token (the one in `dockerhub-credentials`). Do not rotate it for this.
   ```bash
   ( read -rsp 'Docker Hub access token: ' DOCKERHUB_TOKEN; echo; export DOCKERHUB_TOKEN
     $P ansible/playbooks/vault.yml --tags seed )
   ```
   Without `DOCKERHUB_TOKEN`, `seed` writes only the simulation secret and keeps an existing Docker Hub entry.
   Paste the token once: `seed` refuses a token that contains the `dckr_pat_` prefix twice or consists of
   two identical halves (a double paste), and writes nothing.
6. **Verify:** `$P ansible/playbooks/vault.yml --tags verify` must end with `VAULT VERIFY PASSED`.
7. **Jenkins plugin:** *Manage Jenkins > Plugins > Available plugins*, "HashiCorp Vault"
   (`hashicorp-vault-plugin`), *Install* (its dependencies are already installed, so no restart should be
   needed). Do not restart Jenkins unless you choose to.
8. **Jenkins credential `vault-approle`**, kind *Vault App Role Credential*, Global, path `approle`.
   With a Jenkins API token in `/root/.config/jenkins/cli-auth` ([jenkins.md](jenkins.md#create-ipl-simulation-secret-from-the-wsl-file-value-never-displayed)),
   the values go from the files into Jenkins without being displayed:
   ```bash
   J="http://$(ip route show default | awk '{print $3; exit}'):8081/"
   python3 -c 'import sys, html
   r = open("/root/.config/vault/jenkins-role-id").read().strip()      # the files end with a newline
   s = open("/root/.config/vault/jenkins-secret-id").read().strip()
   sys.stdout.write("<com.datapipe.jenkins.vault.credentials.VaultAppRoleCredential><scope>GLOBAL</scope>"
     "<id>vault-approle</id><description>Vault AppRole jenkins (policy jenkins-ci, read-only)</description>"
     "<roleId>" + html.escape(r) + "</roleId><secretId>" + html.escape(s) + "</secretId><path>approle</path>"
     "</com.datapipe.jenkins.vault.credentials.VaultAppRoleCredential>")' \
   | java -jar /root/jenkins-agent/jenkins-cli.jar -http -s "$J" -auth @/root/.config/jenkins/cli-auth \
       create-credentials-by-xml system::system::jenkins _
   ```
   Without an API token, use *Manage Jenkins > Credentials > System > Global > Add Credentials*: copy each
   value with `clip.exe < /root/.config/vault/jenkins-role-id` (then `jenkins-secret-id`) and paste it into
   *Role ID* / *Secret ID*. Afterwards clear the clipboard and its history (Win+V).
9. **Check job** `ipl-vault-check`: *New Item > Pipeline*. Paste [ci/vault-check.Jenkinsfile](../ci/vault-check.Jenkinsfile)
   as the pipeline script (Groovy sandbox on), or use *Pipeline script from SCM* with that script path once
   the branch is on GitHub. Run it with `SECRETS_FROM=vault`, then with `SECRETS_FROM=jenkins`. Both must pass.
10. **Use it:** *Build with Parameters > SECRETS_FROM = vault* on `ipl-win-predictor`. Webhook builds keep
    the default (`jenkins`) until the default is changed in the `Jenkinsfile`. Keep the Jenkins credentials
    until Vault-mode builds have succeeded.

## After a Vault restart

A pod restart (Docker Desktop restart, node restart, redeploy) starts an empty Vault. The port-forward
script reconnects by itself. Then:

```bash
$P ansible/playbooks/vault.yml --tags configure,seed,verify    # with the hidden-prompt subshell from step 5
```

The `vault-approle` credential in Jenkins stays valid, because the same role_id and secret_id are
registered again. Until the reseed, `SECRETS_FROM=vault` builds fail in the first `withVault` step with
an authentication or permission error. Use `SECRETS_FROM=jenkins` meanwhile.

## Rotate the root token

Needed if the root token may have been exposed. Dev mode re-creates the root token from the Secret
`vault/vault-dev-root` at every pod start, so revoking it alone does not last, and `deploy` updates the
Secret without restarting the pod. The restart empties Vault, so reseed afterwards (Docker Hub token at
the hidden prompt again):

```bash
shred -u /root/.config/vault/root-token                     # old token
$P ansible/playbooks/vault.yml --tags deploy                # new random token -> file (0600) and Secret
kubectl --context docker-desktop -n vault rollout restart deployment/vault
kubectl --context docker-desktop -n vault rollout status deployment/vault --timeout=180s
$P ansible/playbooks/vault.yml --tags configure             # port-forward reconnects by itself
( read -rsp 'Docker Hub access token: ' DOCKERHUB_TOKEN; echo; export DOCKERHUB_TOKEN
  $P ansible/playbooks/vault.yml --tags seed )
$P ansible/playbooks/vault.yml --tags verify                # VAULT VERIFY PASSED
```

`verify` logs in with the AppRole, so it does not prove that the old root token is gone. Check that
separately: `auth/token/lookup-self` with the old token must return 403 (send the token from a 0600 file
with `curl -H @file`, never on the command line). The AppRole role_id and secret_id are unchanged, so the
Jenkins credential `vault-approle` keeps working.

## Security notes

- No secret is in Git, in a manifest, on a command line or in an environment file. The Docker Hub token
  exists only in the environment of one `ansible-playbook` run and in Vault.
- Dev mode **prints the root token in the Vault pod's log** (`kubectl -n vault logs`). Treat the pod log as
  sensitive. Task 8 (ELK) must not ship logs from the `vault` namespace.
- Anyone with cluster-admin (the local kubeconfig) or root in WSL can read the root token. On this
  single-user machine those already have full control.
- To replace the AppRole secret_id: delete `/root/.config/vault/jenkins-secret-id`, run `configure`, update
  the `vault-approle` credential. The old secret_id stays valid until Vault restarts, or until it is
  destroyed with the root token (`auth/approle/role/jenkins/secret-id/destroy`).

## Verification

| # | Check | How | Expected |
|---|---|---|---|
| 1 | Pod Ready | `kubectl -n vault get pods` | `vault-...  1/1 Running` |
| 2 | Reachable from the Windows controller, loopback only | [Network exposure](#network-exposure) commands | 200 on 127.0.0.1; LAN IP refused; only listener 127.0.0.1 |
| 3 | KV v2 | `vault.yml --tags verify` | `kv version 2` |
| 4 | AppRole works | same | `AppRole login: OK, policies default, jenkins-ci, TTL 1200s` |
| 5 | Jenkins reads the secrets | `ipl-vault-check` with `SECRETS_FROM=vault` | stages 1 and 2 pass |
| 6 | Unrelated secrets denied | `verify` (6 requests) and check-job stage 3 | all `403` |
| 7 | Docker Hub login, no push | `verify` and check-job stage 1 | `OK (nothing pushed)` |
| 8 | Simulation secret = running app's | `verify` and check-job stage 2 | `matches running backend: True` |
| 9 | No secrets in logs or the repository | Search the check job's console log and `git diff` for the values (by hash or a short local script, never by printing them) | none found; values appear as `****` |
| 10 | Fallback | `ipl-vault-check` with `SECRETS_FROM=jenkins`; normal `ipl-win-predictor` builds | pass |

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `VAULT FAILED: no unsealed Vault at http://127.0.0.1:8200` | Port-forward not running, or pod not Ready. Start `scripts/vault-port-forward.sh`; `kubectl -n vault get pods` |
| `AppRole login returned HTTP 400` in verify | Vault was restarted and not reseeded (run `configure`), or the request did not come from 127.0.0.1 (`vault_jenkins_bound_cidrs`) |
| Jenkins: `Connection refused` to 127.0.0.1:8200 | Port-forward not running, or WSL localhost forwarding disabled (`localhostForwarding=false` in `.wslconfig`) |
| Jenkins: `invalid role or secret ID` (AppRole login fails) | Vault was restarted: run `configure,seed`. Or the credential holds other values: recreate it from the files (step 8) |
| Jenkins: `Access denied to Vault path '...'` (the plugin's message for an HTTP 403) | The path is not in policy `jenkins-ci`. Expected for `secret/ipl/elk/kibana`. For the two pipeline paths: Vault was restarted and not reseeded (`configure,seed`), or the path in the Jenkinsfile is wrong |
| Jenkins: `Vault credentials not found for '...'` (HTTP 404) | The secret is not seeded: run `seed` |
| `SEED FAILED: DOCKERHUB_TOKEN looks like the token pasted twice` | Re-run `seed` and paste the token once. Nothing was written |
| `No such DSL method 'withVault'` | Plugin not installed (step 7). Only `SECRETS_FROM=vault` builds need it |
| `SEED FAILED: ... differs from the secret the running backend uses` | The local secret file is not the deployed secret. Nothing was written; do not rotate the secret here |
