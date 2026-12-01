# Scripts

Helper scripts for demonstrating and measuring deployments. Both are read-only towards the cluster:
they only send HTTP requests or run `kubectl get`.

| Script | Purpose | Runs in |
|---|---|---|
| `rollout_probe.py` | Sends a steady stream of requests to the backend and reports every failure, the longest gap between successful responses, and which commit and pod answered over time. | WSL or Windows (Python 3.8+, standard library only) |
| `rollout_watch.sh` | Samples the Deployment's pods during a rollout and checks that Ready pods never drop below `replicas - maxUnavailable` and running pods never exceed `replicas + maxSurge`. Prints the ReplicaSet scaling events at the end. | WSL (needs `kubectl` for the `docker-desktop` context) |

Both exit with status `0` on success (no failed requests / limits held) and `1` otherwise, so they can
also be used in automation.

Tests for both scripts (standard library only; the probe tests use a local test HTTP server, the
watcher tests use a fake `kubectl` and need bash, so run them in WSL):
`python3 -m unittest discover -s scripts/tests -v`

## Keep-alive clients and `--retry-reused`

`--mode keepalive` sends every request over one persistent connection. When a pod is shut down during
a rolling update it closes its idle keep-alive connections, so the next request on such a connection
can fail with no HTTP response (`RemoteDisconnected`). Browsers and most HTTP client libraries retry an
idempotent request once on a new connection in that case.

`--retry-reused` (keepalive mode only) measures that client behaviour without hiding anything:

- Only a failure **without any HTTP response** on a **reused** connection is retried, once, on a fresh
  connection. HTTP error responses and failures on fresh connections are never retried.
- The original attempt stays recorded as failed: `failed`, `succeeded`, the CSV `ok` column and the
  exit status all describe first attempts only, exactly as without the option.
- A separate `retry` section reports initial failures, retries attempted, retries recovered, final
  unrecovered failures, and the longest gap between successful responses counting recovered retries.

Output additions, only when `--retry-reused` is given (everything else is unchanged):

| Output | Addition |
|---|---|
| CSV | Columns appended after the original seven: `reused`, `retried`, `retry_ok`, `retry_status`, `retry_latency_ms`, `retry_git_commit`, `retry_instance`, `retry_error` |
| `--summary-json` | Key `retry`: `enabled`, `initial_failures`, `retries_attempted`, `retries_recovered`, `final_unrecovered_failures`, `max_gap_between_final_successes_s`, `max_gap_final_started_at`, `retried_requests` (one entry per retried request) |
| Console | `RETRY` lines after each retried failure, and `Retry (reused)` lines in the summary |

## Demonstrating a zero-downtime rolling update

Use three WSL terminals (as the Jenkins agent user, `root`), from the repository root.

1. **Watch the pods** (stops after 180 s, or Ctrl+C):
   ```bash
   bash scripts/rollout_watch.sh -t 180 -o /tmp/rollout-watch.csv
   ```
2. **Send traffic** through the Service's published address:
   ```bash
   python3 scripts/rollout_probe.py --duration 150 --csv /tmp/rollout-probe.csv
   # long-lived client variant, raw:
   python3 scripts/rollout_probe.py --mode keepalive --duration 150
   # long-lived client variant that retries like a browser (original failures still reported):
   python3 scripts/rollout_probe.py --mode keepalive --retry-reused --duration 150
   ```
3. **Deploy the new, already published image** (wait ~20 s after starting the probe):
   ```bash
   ANSIBLE_CONFIG=ansible/ansible.cfg /root/.venvs/spe-ansible/bin/ansible-playbook \
     ansible/playbooks/deploy.yml -e app_image_tag=<12-character commit SHA>
   ```

What to look for:

- `rollout_watch.sh` prints `RESULT: LIMITS HELD`: there were always at least 2 Ready pods and never
  more than 3 running pods, and the events show the new ReplicaSet scaling up before the old one scales down.
- `rollout_probe.py` prints `RESULT: ZERO FAILED REQUESTS` and a transition from the old commit to the
  new one, with the new pods listed by name (the `instance` field of `/version`).
- `deploy.yml` ends with `ROLLOUT VERIFIED` from the `rollout_verify` role.

From Windows, the probe also runs against the same address: `python scripts\rollout_probe.py --duration 150`.

## Demonstrating a safely failed rollout

Make new pods fail their readiness check only (liveness keeps using `/health`, so containers are not
restarted), while the watcher and probe run as above:

```bash
ANSIBLE_CONFIG=ansible/ansible.cfg /root/.venvs/spe-ansible/bin/ansible-playbook \
  ansible/playbooks/deploy.yml -e app_image_tag=<currently deployed tag> -e app_readiness_path=/does-not-exist
```

Expected: one new pod stays NotReady, both existing pods keep serving (probe: zero failed requests,
watcher: limits held), Kubernetes reports `ProgressDeadlineExceeded` after `progressDeadlineSeconds`
(120 s), and the playbook fails with `ROLLOUT VERIFY FAILED`. Re-running the normal deployment command
(without the override) restores the healthy configuration.
