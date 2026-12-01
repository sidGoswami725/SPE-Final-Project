#!/usr/bin/env bash
# Samples the pods of a Deployment during a rolling update and checks the availability limits that
# the Deployment's strategy promises:
#   - Ready, non-terminating pods never drop below   replicas - maxUnavailable   (2 - 0 = 2 here)
#   - non-terminating pods never exceed               replicas + maxSurge         (2 + 1 = 3 here)
# Prints a line whenever the pod picture changes, optionally writes every sample to CSV, and at the
# end prints a summary plus the Deployment's ScalingReplicaSet events seen during the run.
#
# Read-only: only `kubectl get` is used. Run it in WSL (where kubectl is configured), e.g. in one
# terminal while the deployment runs in another:
#   scripts/rollout_watch.sh -t 120 -o /tmp/watch.csv
#
# Exit status: 0 if the limits held for every sample, 1 if any sample broke them, 2 on usage errors.
set -uo pipefail

NAMESPACE=ipl
DEPLOYMENT=ipl-backend
SELECTOR=""
CONTEXT=docker-desktop
INTERVAL=0.5
DURATION=0
CSV=""
MIN_READY=""
MAX_PODS=""

usage() {
  cat <<EOF
Usage: $0 [options]
  -n NAMESPACE     namespace (default: $NAMESPACE)
  -d DEPLOYMENT    deployment name (default: $DEPLOYMENT)
  -l SELECTOR      pod label selector (default: app.kubernetes.io/name=<deployment>)
  -c CONTEXT       kubectl context (default: $CONTEXT)
  -i SECONDS       sampling interval (default: $INTERVAL)
  -t SECONDS       run time; 0 = until Ctrl+C (default: $DURATION)
  -o FILE          write every sample (one row per pod) to this CSV file
  -r N             minimum Ready non-terminating pods (default: replicas - maxUnavailable)
  -m N             maximum non-terminating pods (default: replicas + maxSurge)
  -h               show this help
EOF
}

while getopts "n:d:l:c:i:t:o:r:m:h" opt; do
  case "$opt" in
    n) NAMESPACE=$OPTARG ;; d) DEPLOYMENT=$OPTARG ;; l) SELECTOR=$OPTARG ;; c) CONTEXT=$OPTARG ;;
    i) INTERVAL=$OPTARG ;; t) DURATION=$OPTARG ;; o) CSV=$OPTARG ;; r) MIN_READY=$OPTARG ;; m) MAX_PODS=$OPTARG ;;
    h) usage; exit 0 ;; *) usage; exit 2 ;;
  esac
done
SELECTOR=${SELECTOR:-app.kubernetes.io/name=$DEPLOYMENT}
K=(kubectl --context "$CONTEXT" -n "$NAMESPACE")

spec=$("${K[@]}" get deploy "$DEPLOYMENT" -o jsonpath='{.spec.replicas} {.spec.strategy.rollingUpdate.maxUnavailable} {.spec.strategy.rollingUpdate.maxSurge}') \
  || { echo "ERROR: cannot read deployment $NAMESPACE/$DEPLOYMENT" >&2; exit 2; }
read -r REPLICAS MAX_UNAVAILABLE MAX_SURGE <<<"$spec"
if [[ -z "$MIN_READY" || -z "$MAX_PODS" ]] && [[ "$MAX_UNAVAILABLE$MAX_SURGE" == *%* ]]; then
  echo "ERROR: percentage maxSurge/maxUnavailable; pass -r and -m explicitly" >&2; exit 2
fi
MIN_READY=${MIN_READY:-$((REPLICAS - MAX_UNAVAILABLE))}
MAX_PODS=${MAX_PODS:-$((REPLICAS + MAX_SURGE))}

START_UTC=$(date -u +%Y-%m-%dT%H:%M:%SZ)
START_EPOCH=$(date +%s)
echo "rollout_watch: $NAMESPACE/$DEPLOYMENT (selector $SELECTOR), replicas=$REPLICAS maxSurge=$MAX_SURGE maxUnavailable=$MAX_UNAVAILABLE"
echo "limits: Ready non-terminating >= $MIN_READY, non-terminating <= $MAX_PODS; sampling every ${INTERVAL}s - Ctrl+C to stop"
[[ -n "$CSV" ]] && echo "time,pod,template_hash,ready,terminating,image" >"$CSV"

STOP=0
trap 'STOP=1' INT TERM
samples=0; errors=0; violations=0; min_ready=""; max_active=0; last_picture=""
# Fields are separated by "|" (not tabs): `read` merges consecutive whitespace delimiters, which would
# drop the empty deletionTimestamp of a running pod and shift the remaining fields.
JSONPATH='{range .items[*]}{.metadata.name}{"|"}{.metadata.labels.pod-template-hash}{"|"}{.status.conditions[?(@.type=="Ready")].status}{"|"}{.metadata.deletionTimestamp}{"|"}{.spec.containers[0].image}{"\n"}{end}'

while [[ $STOP -eq 0 ]]; do
  now=$(date +%H:%M:%S.%3N)
  if ! pods=$("${K[@]}" get pods -l "$SELECTOR" -o jsonpath="$JSONPATH" 2>/dev/null); then
    errors=$((errors + 1)); echo "$now WARNING: kubectl get pods failed"; sleep "$INTERVAL"; continue
  fi
  samples=$((samples + 1))
  ready=0; active=0; terminating=0; picture=""
  while IFS='|' read -r name hash rdy deleted image; do
    [[ -z "$name" ]] && continue
    if [[ -n "$deleted" ]]; then
      terminating=$((terminating + 1)); state="TERMINATING"
    else
      active=$((active + 1)); state=$([[ "$rdy" == "True" ]] && echo "Ready" || echo "NotReady")
      [[ "$rdy" == "True" ]] && ready=$((ready + 1))
    fi
    picture+=" ${name##*-}(${hash:0:5},${image##*:},$state)"
    [[ -n "$CSV" ]] && echo "$now,$name,$hash,$rdy,$([[ -n "$deleted" ]] && echo true || echo false),$image" >>"$CSV"
  done <<<"$pods"

  [[ -z "$min_ready" || $ready -lt $min_ready ]] && min_ready=$ready
  [[ $active -gt $max_active ]] && max_active=$active
  flag=""
  if [[ $ready -lt $MIN_READY || $active -gt $MAX_PODS ]]; then violations=$((violations + 1)); flag="  <-- LIMIT BROKEN"; fi
  summary_line="ready=$ready active=$active terminating=$terminating |$picture"
  if [[ "$summary_line" != "$last_picture" || -n "$flag" ]]; then
    echo "$now $summary_line$flag"; last_picture=$summary_line
  fi

  if [[ "$DURATION" != "0" ]] && (( $(date +%s) - START_EPOCH >= ${DURATION%.*} )); then break; fi
  sleep "$INTERVAL"
done

echo
echo "========== rollout_watch summary =========="
echo "Samples          : $samples (kubectl errors: $errors), from $START_UTC for $(( $(date +%s) - START_EPOCH ))s"
echo "Min Ready pods   : ${min_ready:-n/a} (limit >= $MIN_READY)"
echo "Max running pods : $max_active (limit <= $MAX_PODS)"
echo "ReplicaSet events during the run:"
# Core events usually set lastTimestamp and leave eventTime null (newer ones may do the opposite), and
# jsonpath prints a JSON null as the text "null". Emit both fields and use the first real one; events
# without any timestamp are skipped.
"${K[@]}" get events --field-selector "involvedObject.kind=Deployment,involvedObject.name=$DEPLOYMENT" \
  -o jsonpath='{range .items[*]}{.lastTimestamp}{"\t"}{.eventTime}{"\t"}{.reason}{"\t"}{.message}{"\n"}{end}' 2>/dev/null \
  | awk -F'\t' -v start="$START_UTC" '
      { t = ($1 != "" && $1 != "null") ? $1 : (($2 != "" && $2 != "null") ? $2 : "") }
      t != "" && substr(t,1,19) >= substr(start,1,19) { print "  " t "\t" $3 "\t" $4 }' | sort
if [[ $samples -eq 0 ]]; then
  echo "RESULT           : NO SAMPLES"; exit 1
elif [[ $violations -eq 0 ]]; then
  echo "RESULT           : LIMITS HELD in all $samples samples"; exit 0
else
  echo "RESULT           : LIMITS BROKEN in $violations of $samples samples"; exit 1
fi
