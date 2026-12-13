#!/usr/bin/env bash
# Records the backend autoscaling state every INTERVAL seconds (docs/kubernetes.md, "Autoscaling"):
# HPA current/target CPU and replicas, Deployment desired/ready replicas, and per-pod CPU from Metrics
# Server. Read-only: it only runs kubectl get/top. Stop with Ctrl+C, or pass a duration in seconds.
#
#   bash scripts/hpa_watch.sh [duration_seconds] [interval_seconds] | tee hpa-watch.log
set -uo pipefail

duration="${1:-0}"          # 0 = until Ctrl+C
interval="${2:-15}"
context="${K8S_CONTEXT:-docker-desktop}"
ns="${K8S_NAMESPACE:-ipl}"
k() { kubectl --context "$context" -n "$ns" "$@"; }

start=$(date +%s)
while :; do
    now=$(date +%s)
    hpa=$(k get hpa ipl-backend --no-headers \
        -o custom-columns='CPU:.status.currentMetrics[0].resource.current.averageUtilization,TARGET:.spec.metrics[0].resource.target.averageUtilization,CUR:.status.currentReplicas,DESIRED:.status.desiredReplicas' 2>/dev/null \
        | awk '{printf "cpu=%s%%/%s%% replicas=%s desired=%s", $1, $2, $3, $4}')
    dep=$(k get deployment ipl-backend --no-headers \
        -o custom-columns='SPEC:.spec.replicas,READY:.status.readyReplicas' 2>/dev/null \
        | awk '{printf "deploy spec=%s ready=%s", $1, $2}')
    pods=$(k top pods -l app.kubernetes.io/name=ipl-backend --no-headers 2>/dev/null \
        | awk '{printf "%s%s=%s", (NR > 1 ? " " : ""), substr($1, length($1) - 4), $2}')
    printf '%s t=%4ss | hpa %s | %s | pod cpu: %s\n' "$(date +%H:%M:%S)" "$((now - start))" \
        "${hpa:-n/a}" "${dep:-n/a}" "${pods:-n/a}"
    if [ "$duration" -gt 0 ] && [ $((now - start)) -ge "$duration" ]; then
        break
    fi
    sleep "$interval"
done
