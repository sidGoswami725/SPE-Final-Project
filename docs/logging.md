# Centralized logging: Filebeat, Logstash, Elasticsearch, Kibana

The ELK stack of the project, in its own namespace `logging` of Docker Desktop Kubernetes, deployed by Ansible
from WSL **one stage at a time**. It is sized for the 16 GB Windows development PC. The backend writes one JSON
object per log line (backend/README.md, "Logging"; docs/contracts.md, section 6). Logstash keeps only the
fields listed in that contract and stores them in Elasticsearch, and Kibana shows them.

**Status:** all components, the index template, the retention policy and the dashboard are implemented and
validated statically. Nothing has been deployed to the cluster yet.

Filebeat reads the `ipl` namespace's logs **through the Kubernetes API**, not from the node's log files. Its
service account may read pods and pod logs in `ipl` and nothing else. See
[Collector isolation](#collector-isolation).

```
                                 namespace logging (PSA restricted, ClusterIP Services only)
 kube-apiserver ──HTTPS, token──► Filebeat ──TLS──► Service logstash:5044 ──► Logstash ──HTTPS, logstash_writer──► Service elasticsearch:9200
 (pods/log in ipl only)          (pod in logging)   own CA                       allow-list, scrubbing                 │
                                                                                                ▼
 browser (Windows) ──► 127.0.0.1:5601 ──► port-forward ──► Service kibana:5601 ──► Kibana ──kibana_system──► elasticsearch-0
 curl (WSL)        ──► 127.0.0.1:9200 ──► port-forward ──► Service elasticsearch:9200                         └─ PVC data-elasticsearch-0
```

## Resources

| | Elasticsearch | Kibana | Logstash | Filebeat |
|---|---|---|---|---|
| Image (pinned, one version) | `elasticsearch:9.5.7` | `kibana:9.5.7` | `logstash:9.5.7` | `filebeat:9.5.7` |
| Compressed image size | 777 MB | 552 MB | 549 MB | 141 MB |
| Kind | StatefulSet, 1 replica | Deployment, 1, `Recreate` | Deployment, 1, `Recreate` | Deployment, 1, `Recreate` |
| CPU request / limit | 250m / 1 | 100m / 1 | 50m / 500m | 50m / 200m |
| Memory request / limit | 1Gi / 1280Mi | 768Mi / 1536Mi | 512Mi / 768Mi | 64Mi / 200Mi |
| Heap | JVM 512 MiB (fixed) | Node.js 1024 MiB (512 ran out while loading plugins) | JVM 256 MiB, 1 worker | Go, `max_procs: 1`, default in-memory queue |
| Expected use (estimate) | 0.9–1.1 GB | 0.7–0.9 GB | 0.5–0.65 GB | 0.05–0.1 GB |
| Startup budget | 10 min (TCP) | 10 min (`GET /login`) | 10 min (TCP 5044) | none (serves no port) |
| Liveness | TCP only | TCP only | TCP only | |

Images come from `docker.elastic.co`. All four Elastic Stack components must use the same version. 9.5.7 was the
newest release with images for all four when this was written.

- **Total:** requests 450m CPU / 2368Mi, limits 2.7 CPU / 3784Mi. About 2.3–2.7 GB expected in use.
- **Filebeat is a single Deployment, not a DaemonSet:** it reads logs from the API, so it doesn't need to run on
  the node that holds them. Polling every 10 s, it adds a few small API requests per `ipl` container.
- **Liveness probes are plain TCP checks:** a slow but working component is never restarted. The startup budgets
  are generous because a first start on a PC that is paging is slow.
- **Elasticsearch memory:** the heap is 40% of the limit; the rest is off-heap memory.
  - Machine learning, Watcher and the GeoIP download are off.
  - mmap is used only if the VM's `vm.max_map_count` is at least 262144. The WSL kernel's default is 65530; below
    the threshold the stage sets `node.store.allow_mmap=false`, which only makes index reads slightly slower.
- **Memory on this PC:**
  - Docker Desktop's VM (WSL 2) can use about 7.6 GiB and takes it from Windows.
  - Docker Desktop with the cluster, application and Vault takes about 2–2.5 GB before ELK.
  - With the full stack, Windows keeps about 1–1.5 GB available only if browsers are mostly closed.
  - Image pulls temporarily grow the VM's cache by 1–2 GB, which WSL returns to Windows slowly.

**Memory checks:** before a stage first creates its workload, it reads Windows' available memory (through WSL
interop) and the VM's `MemAvailable`. If either is too low, the stage refuses before changing anything:

| Stage | Windows minimum | VM minimum |
|---|---|---|
| `elasticsearch` | 1536 MiB | 2048 MiB |
| `kibana` | 1536 MiB | 1536 MiB |
| `pipeline` (Logstash and Filebeat) | 1024 MiB | 1024 MiB |

- **Re-runs:** re-running a stage that is already deployed adds no memory and skips the check.
- **Override:** `-e elk_skip_memory_check=true` skips the check; the values are still shown. Use it only knowingly.

## Files

| Path | Purpose |
|---|---|
| `k8s/logging/*.yaml.j2` | Namespace, Services, Elasticsearch StatefulSet, Kibana, Logstash and Filebeat Deployments, ConfigMaps, Filebeat's service account, Role and RoleBinding |
| `k8s/logging/filebeat/` | `filebeat.yml.j2` (configuration) and `ipl-pod-logs.cel` (the program that reads the logs from the API) |
| `k8s/logging/logstash/` | `pipeline.conf.j2` (input, filters, output) and `sanitize.rb` (allow-list and scrubbing) |
| `k8s/logging/elasticsearch/` | Retention policy, index template, writer role (JSON request bodies) |
| `k8s/logging/kibana/` | Dashboard: `ipl-dashboard.yml` (readable source) and `ipl-dashboard.ndjson.j2` (import format) |
| `ansible/roles/elk/` | Stages, verification, removal, purge (`defaults/main.yml`: versions, resources, thresholds) |
| `ansible/playbooks/logging.yml` | Runs one stage per tag |
| `scripts/logging-port-forward.sh` | Kibana and Elasticsearch on 127.0.0.1 only |

## Security

- **Authentication and HTTPS:**
  - Elasticsearch has no anonymous access: it answers 401 without credentials.
  - Its REST API uses HTTPS with a private CA created by Ansible. The CA's private key is deleted right after
    signing.
  - Kibana and Logstash verify the certificate fully (`full`). The transport port listens on 127.0.0.1 only.
- **Least privilege:**
  - Kibana connects as the built-in `kibana_system` user.
  - Logstash connects as `logstash_writer`, whose role `ipl_logstash_writer` allows only `create_doc` and
    `auto_configure` on the data stream `ipl-logs`, plus cluster `monitor`.
  - That means no reading, updating or deleting, no other index, and no security or template management.
    `verify-pipeline` proves this with `_has_privileges`.
  - People sign in to Kibana as `elastic`.
- **Generated secrets, kept only in the cluster.** Each Secret is generated on first use (random `[A-Za-z0-9]`)
  and **never regenerated**:

  | Secret | Keys | Created by stage | Used by |
  |---|---|---|---|
  | `elasticsearch-credentials` | `elastic-password`, `kibana-system-password` | elasticsearch | Elasticsearch, Kibana, Ansible |
  | `kibana-encryption-keys` | `security`, `saved-objects`, `reporting` | elasticsearch | Kibana |
  | `elasticsearch-tls` | `ca.crt`, `tls.crt`, `tls.key` | elasticsearch | Elasticsearch; Kibana and Logstash get `ca.crt` only |
  | `logstash-writer-credentials` | `password` | pipeline | Logstash, Ansible |
  | `logstash-beats-tls` | `ca.crt`, `tls.crt`, `tls.key` (own CA) | pipeline | Logstash; Filebeat gets `ca.crt` only |

  - **Where they never appear:** in Git, in a file on this PC, or in any output. Every task that handles a value
    has `no_log`, and Secrets are not created with `kubectl apply` (which would copy the values into an
    annotation).
  - **How Ansible sends credentials:** in requests made with `curl` inside the Elasticsearch pod, with the
    credentials **and** request bodies on curl's standard input (`-K -`). They never appear on a command line,
    in a process list or in a loop item.
  - **Where the components read them:** only as environment variables from `secretKeyRef`. The Logstash pipeline
    reads `${LOGSTASH_WRITER_PASSWORD}`.
- **Local only:**
  - All four Services are ClusterIP; Docker Desktop's LoadBalancers would bind to every interface, so none is
    used.
  - Access goes through `kubectl port-forward --address 127.0.0.1`.
  - Logstash's own API listens on 127.0.0.1 inside its pod.
- **Pods:**
  - Pod Security Admission `restricted`; non-root uid 1000; no privilege escalation; all capabilities dropped.
  - No host access. Only Filebeat has a service-account token, and only its own short-lived one
    ([Collector isolation](#collector-isolation)).
- **No outbound calls:** telemetry, the newsfeed and the GeoIP download are off.

## What is stored

Three layers keep the `vault` namespace out. Vault runs in development mode, and its log contains the root token.

| Layer | What it does |
|---|---|
| 1. Filebeat | Can read pods and pod logs in `ipl` only; the API server refuses everything else. See [Collector isolation](#collector-isolation). |
| 2. Logstash | Drops every event whose `kubernetes.namespace` is not `ipl`, or that has none. |
| 3. `logstash_writer` | Can write to `ipl-logs` only. |

Logstash (`k8s/logging/logstash/sanitize.rb`, tested outside Logstash) then applies an **allow-list**:
- **Backend JSON lines:** only the fields of docs/contracts.md section 6 are kept, plus `is_error` (1 when
  `status >= 500`, used for the error rate) and `structured: true`.
  - Unknown keys are dropped, for example `cursor`, `session_id`, `authorization`, headers and nested objects.
  - Values must be scalars or flat lists; `ts` becomes `@timestamp`.
- **Other lines** (Nginx, older backend versions) keep only `message`.
- **Every string** has query strings removed (`?` up to the next space or quote). Token-like values are replaced
  by `[REDACTED]`: Vault tokens, Bearer/Basic values, cookie and authorization headers, and `password=`,
  `token=`, `cursor=` and similar. Long messages are cut at 2048 characters.
- **Kept from Filebeat:** only `kubernetes.namespace`, `kubernetes.pod.name` and `kubernetes.container.name`
  (also as `source`). Agent, host, input and label fields are dropped.
- **Timestamps:** `@timestamp` is the backend's `ts` for JSON lines, otherwise the time Kubernetes recorded the
  line.
- **Duplicates:** each document's ID is a SHA-256 of pod, container, the line's Kubernetes timestamp and the raw
  line, so a line sent twice is stored once.

**Storage:**
- Data stream `ipl-logs`, through index template `ipl-logs`: 1 shard and **0 replicas** (green on one node), a
  10 s refresh, and `dynamic: false`. Typed mappings (numeric `latency_ms`, `status`, `win_probability`; keyword
  `teams`, `venue`, `model_version`) let Kibana compute percentiles and counts.
- **Retention** (policy `ipl-logs`): a new backing index daily or at 1 GB, **deleted 7 days later**.
- The data volume is 5Gi on `hostpath`; that storage class doesn't enforce the size.

## Collector isolation

**Why not read log files:** with Docker as the container runtime, every container's log on the node is a file
under `/var/lib/docker/containers/<container id>/`. The per-namespace names under `/var/log/pods` and
`/var/log/containers` are only symlinks to those files. A classic Filebeat DaemonSet has to mount that whole
directory, so it could read Vault's log, which contains the development root token. A namespace filter in its
configuration would not change what the pod can read.

**What Filebeat does instead:** every 10 s its CEL input (`k8s/logging/filebeat/ipl-pod-logs.cel`):
1. lists the pods of `ipl`;
2. for each started container, requests `GET /api/v1/namespaces/ipl/pods/<pod>/log?timestamps=true`, from the
   last line it already sent (the first time, the last 1000 lines);
3. sends each new line to Logstash with the namespace, pod and container names taken from the API object.

Each request returns at most 1 MiB; a busier container catches up on the following runs.

### Permissions

Filebeat runs as service account `filebeat-ipl-reader` in namespace `logging`. Its only permissions are:

| Object | Namespace | Grants |
|---|---|---|
| Role `logging-filebeat-reader` | `ipl` | `get`, `list` on `pods`; `get` on `pods/log` (core API group) |
| RoleBinding `logging-filebeat-reader` | `ipl` | that Role to `logging/filebeat-ipl-reader` |

There is no ClusterRole, ClusterRoleBinding or wildcard. A RoleBinding grants only inside its own namespace, so
the account can read nothing in `vault`, `logging`, `kube-system` or any other namespace. It also can't
`watch`, read Secrets or ConfigMaps, `exec`, port-forward or change anything, even in `ipl`. On Kubernetes 1.24
and later these are the only permissions besides the built-in discovery ones every account has.

`get pods` shows pod specs. They hold no secret values: Secrets are only referenced by name (`secretKeyRef`).

### How Vault is kept out

1. **The API server:** the only layer that matters for the token. A request for Vault's logs (or any other
   namespace) is refused with 403 before any data is read. This doesn't depend on Filebeat's configuration or
   program.
2. **No host access:** the pod has no `hostPath` volume, no host network or PID, and runs non-root with a
   read-only root filesystem. It cannot open the node's log files.
3. **The program:** it names no namespace itself. It uses `state.namespace` (`ipl`) from the configuration, and
   only pods returned for that namespace.
4. **Logstash** drops anything not labelled `ipl`, and **`logstash_writer`** can only write to `ipl-logs`.

**Checks:**
- **The `pipeline` stage** refuses to create the Role if the source namespace is `vault`, `logging` or a system
  namespace.
- **Before the Filebeat pod is created**, the `pipeline` stage asks the API server what the new account may do
  (`kubectl auth can-i --as`, read-only, 20 actions). The 3 actions in `ipl` must be allowed; every Vault,
  other-namespace and write action must be denied. The answers include the account's groups.
  - The RoleBinding in `ipl` must be the account's only binding, and no binding may grant anything to all
    service accounts (or all in `logging`). Some Docker Desktop versions shipped such a binding.
  - The only exception is the built-in `system:service-account-issuer-discovery` binding, which serves public keys
    only.
  - If anything differs, the stage stops without creating Filebeat's ConfigMap or Deployment.
- **`verify-pipeline`** repeats the same checks and also requires the Role to have exactly the rules above.
- **The static validation** computes the account's complete permission set from the rendered manifests and
  scans the repository for other bindings. It also replays the same 20 requests. Deliberately broken copies
  (binding moved to `vault`, Role widened, ClusterRoleBinding added, input namespace changed, hostPath added) are
  all rejected.

### Token

- **Not the automatic token:** the pod sets `automountServiceAccountToken: false`. Instead it mounts its own
  projected token at `/var/run/secrets/ipl-reader/token`, with a lifetime of 1 hour. It also mounts the
  cluster's public CA from ConfigMap `kube-root-ca.crt`; Filebeat verifies the API server's certificate (`full`).
- **Rotation:** the kubelet writes a new token after 80% of its lifetime (about 48 minutes). Filebeat re-reads the
  file every minute (`auth.file.refresh_interval: 1m`), so the new token is in use at least 11 minutes before the
  old one expires. The token is valid only while this pod exists.
- **Where it never appears:** it is added to requests by Filebeat's `auth.file`. It never appears in the program's
  state, in events or in logs.
- **File permissions:** the file is mode 0600, owned by uid 1000 (the pod sets no `fsGroup`). Filebeat refuses a
  token file that others can read.

### Possible short log loss

Filebeat reads the logs that Kubernetes still holds, so a few seconds of logs can be lost:

| Event | What can be lost |
|---|---|
| A pod is deleted (rollout, autoscaler scale-down, eviction) | The lines written after the last poll, if the pod disappears from the API before the next poll: up to about 10 s. Lines written during graceful termination are read as long as the pod is still listed. |
| A container restarts in its pod | The previous instance's last lines after the last poll (up to about 10 s). Filebeat reads only the current instance. |
| Filebeat itself is restarted or redeployed | Its position is kept on an `emptyDir`, so a container restart resumes where it stopped. A new pod starts again from the last 1000 lines of each container; lines already stored are de-duplicated. Older lines written while it was down are lost. |
| Logstash or Elasticsearch is down | Nothing, while Filebeat runs: it waits and resends. Its in-memory queue is lost only if Filebeat restarts at the same time. |

These logs are for monitoring the demo, not an audit record, so this is acceptable. A file-based DaemonSet would
avoid it, but only by giving the collector access to every namespace's logs on the node.

## Staged workflow

Requirements:
- what docs/kubernetes.md lists (WSL root, the Ansible virtualenv, context `docker-desktop`), plus `openssl` in
  WSL;
- Docker Desktop running;
- enough free memory (see [Resources](#resources)).

From WSL as root, in the repository:

```bash
export ANSIBLE_CONFIG=ansible/ansible.cfg
AP="/root/.venvs/spe-ansible/bin/ansible-playbook ansible/playbooks/logging.yml"

$AP --tags elasticsearch          # 1. namespace, Secrets, Services, StatefulSet (first run pulls ~780 MB)
$AP --tags verify-elasticsearch   # 2. 401 without credentials, TLS, version, health, Watcher/ML off, ClusterIP, volume Bound
$AP --tags kibana                 # 3. kibana_system password, Service, Deployment (first run pulls ~550 MB)
$AP --tags verify-kibana          # 4. "available", kibana_system with full TLS verification, ClusterIP
$AP --tags pipeline               # 5. retention policy, template, writer role/user, Logstash, Filebeat (pulls ~690 MB)
$AP --tags verify-pipeline        # 6. policy/template values, writer privileges, Logstash health, Filebeat isolation, ingestion
$AP --tags dashboard              # 7. import the Kibana dashboard
```

- **One stage at a time:** without `--tags` the playbook only prints its usage. Check memory (`kubectl top pods
  -n logging`, Task Manager) before the next stage.
- **Verification:** each verify stage is read-only and ends with `RESULT: VERIFIED` or `FAILED`.
- **Re-running a stage** changes nothing that's already in place. It never recreates the data volume and never
  regenerates a Secret.
- **`-e elk_filebeat_enabled=false`** deploys and verifies Logstash without Filebeat.
- **Ingestion check:** `verify-pipeline` requires that documents arrive and that none comes from outside `ipl`.
  None may contain `?`, `hvs.`, `cursor=`, `session_id`, `authorization:`, `cookie:`, `bearer` or a forbidden
  field. Run it a minute or so after the stage, once Filebeat has polled.

## Access

Start the port-forward in its own WSL terminal and leave it running:

```bash
bash scripts/logging-port-forward.sh
```

**Kibana:** open <http://127.0.0.1:5601> in a Windows browser and sign in as `elastic`. To get the password
without showing it on the screen, copy it to the Windows clipboard:

```bash
kubectl -n logging get secret elasticsearch-credentials -o jsonpath='{.data.elastic-password}' | base64 -d | clip.exe
```

Paste it into the login form. If Windows clipboard history (Win+V) is on, delete the entry from it afterwards.

**Elasticsearch API** (from WSL). The CA certificate is public and safe to keep:

```bash
kubectl -n logging get secret elasticsearch-tls -o jsonpath='{.data.ca\.crt}' | base64 -d > /root/.config/elk-ca.crt
curl --cacert /root/.config/elk-ca.crt -u elastic https://127.0.0.1:9200/_cluster/health   # curl asks for the password
```

## Dashboard

"IPL Win Predictor - overview" (`/app/dashboards#/view/ipl-overview`) has six panels on the data view `ipl-logs*`:

| Panel | Built from |
|---|---|
| Active model version | the most recent `model_version` |
| Prediction requests over time | `event:prediction`, split by `prediction_type` |
| Request latency p50 / p95 | `latency_ms` of `http_request` events |
| Error rate | average of `is_error` of `http_request` events, shown as a percentage |
| Prediction activity by team | `teams` |
| Prediction activity by venue | `venue` |

The panels fill once the backend with structured logging runs and its logs are collected. The source is
`k8s/logging/kibana/ipl-dashboard.yml`; `--tags dashboard` re-imports it, overwriting the same objects by id.
Drift score is out of scope.

## Teardown

```bash
$AP --tags remove-pipeline                       # Filebeat and Logstash only (frees their memory; the rest stays)
$AP --tags remove                                # all workloads: Filebeat, Logstash, Kibana, Elasticsearch, Services
$AP --tags purge -e elk_purge_confirm=logging    # DESTRUCTIVE: the namespace with all data and Secrets
```

- **`remove` / `remove-pipeline` keep:**
  - the namespace and all Secrets;
  - the data volume (the StatefulSet's volume retention policy is `Retain`);
  - everything stored inside Elasticsearch (logs, policy, template, users, dashboard).

  They report what was kept. A later stage run resumes with the same data and passwords.
- **Filebeat's access goes with it:** both also delete Filebeat's service account and its Role and RoleBinding in
  `ipl` (by name; nothing else in `ipl` is touched).
- **`purge` deletes everything in the namespace:** the data volume (the `hostpath` reclaim policy is `Delete`, so
  the data directory goes too), every Secret and certificate, and the dashboard.
  - It first deletes Filebeat's RoleBinding and Role in `ipl`, which deleting `logging` would leave behind.
  - It runs only with `-e elk_purge_confirm=logging`, the namespace's name. Without it, or with any other value,
    it refuses before contacting the cluster.
  - A later deploy starts from nothing with new credentials.
- **Safety:** all three need their tag explicitly, and they refuse to run if `elk_namespace` is `ipl`, `vault` or
  a system namespace.

Stop the port-forward with Ctrl+C.

## Operations notes

- **After the PC sleeps or Docker Desktop restarts:** the port-forward reconnects by itself. Elasticsearch
  recovers from its volume, and Kibana, Logstash and Filebeat reconnect. Filebeat resumes from where it stopped,
  or from the last 1000 lines of each container if its pod was recreated. Vault comes back empty and needs its own reseed
  (docs/vault.md); ELK does not depend on Vault.
- **Memory pressure:**
  - Free memory with `remove-pipeline` first, then `remove`; both keep the data.
  - Under the autoscaling load test, logs from pods removed by a scale-down can lose up to about 10 s (see
    [Possible short log loss](#possible-short-log-loss)).
  - Don't run the autoscaling load test (up to 5 backend pods) while ELK is running.
  - If Logstash runs out of heap, set `elk_logstash_heap: 384m` and `elk_logstash_memory_limit: 896Mi`.
- **Rotating a password:** change it in Elasticsearch first, then update the Secret. The `elastic` password in the
  Secret only takes effect on the very first start.
- **Limitations:**
  - one node, no snapshots;
  - `hostpath` doesn't enforce the volume size;
  - Kibana itself speaks plain HTTP, but only inside the cluster and through the loopback port-forward;
  - Logstash's Beats port has no client authentication (Docker Desktop doesn't enforce NetworkPolicies), so a pod
    in the cluster could send it events. They would still pass the `ipl` filter and the allow-list.
