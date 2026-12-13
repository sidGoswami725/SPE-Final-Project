#!/usr/bin/env bash
# Make Kibana and Elasticsearch (namespace logging, ClusterIP Services) reachable on this PC only:
#   Kibana         http://127.0.0.1:5601
#   Elasticsearch  https://127.0.0.1:9200  (private CA: docs/logging.md shows how to trust it)
# Run in WSL as root and leave it running (docs/logging.md). WSL forwards the loopback ports to the Windows
# host's 127.0.0.1, so a Windows browser can open Kibana; nothing listens on a LAN address.
# kubectl port-forward ends when its pod goes away (restart, redeploy); each loop reconnects. Ctrl+C stops both.
set -uo pipefail

context="${K8S_CONTEXT:-docker-desktop}"
namespace="${ELK_NAMESPACE:-logging}"

forward() {   # forward <service> <port>
    while true; do
        kubectl --context "$context" -n "$namespace" port-forward --address 127.0.0.1 "service/$1" "$2:$2"
        echo "$1 port-forward exited (status $?); reconnecting in 3 s" >&2
        sleep 3
    done
}

trap 'trap - INT TERM EXIT; kill 0' INT TERM EXIT
forward kibana "${KIBANA_PORT:-5601}" &
forward elasticsearch "${ES_PORT:-9200}" &
wait
