# Scripts

Helper scripts for demonstrating and measuring deployments. Both are read-only towards the cluster:
they only send HTTP requests or run `kubectl get`.

| Script | Purpose | Runs in |
|---|---|---|
| `rollout_probe.py` | Sends a steady stream of requests to the backend and reports every failure, the longest gap between successful responses, and which commit and pod answered over time. | WSL or Windows (Python 3.8+, standard library only) |
| `rollout_watch.sh` | Samples the Deployment's pods during a rollout and checks that Ready pods never drop below `replicas - maxUnavailable` and running pods never exceed `replicas + maxSurge`. Prints the ReplicaSet scaling events at the end. | WSL (needs `kubectl` for the `docker-desktop` context) |

Both exit with status `0` on success (no failed requests / limits held) and `1` otherwise, so they can
also be used in automation.

## Demonstrating a zero-downtime rolling update

Use three WSL terminals (as the Jenkins agent user, `root`), from the repository root.

1. **Watch the pods** (stops after 180 s, or Ctrl+C):
   ```bash
   bash scripts/rollout_watch.sh -t 180 -o /tmp/rollout-watch.csv
   ```
2. **Send traffic** through the Service's published address:
   ```bash
   python3 scripts/rollout_probe.py --duration 150 --csv /tmp/rollout-probe.csv
   # long-lived client variant:
   python3 scripts/rollout_probe.py --mode keepalive --duration 150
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
