#!/usr/bin/env bash
# Make the development-mode Vault (namespace vault, ClusterIP Service) reachable at 127.0.0.1:8200 only.
# Run in WSL as root and leave it running (docs/vault.md). WSL forwards the loopback port to the Windows
# host's 127.0.0.1, where the Jenkins controller reads secrets; nothing listens on a LAN address.
# kubectl port-forward ends when the Vault pod goes away (restart, redeploy); the loop reconnects.
set -uo pipefail

context="${K8S_CONTEXT:-docker-desktop}"
port="${VAULT_PORT:-8200}"

while true; do
    kubectl --context "$context" -n vault port-forward --address 127.0.0.1 service/vault "$port:$port"
    echo "vault port-forward exited (status $?); reconnecting in 3 s" >&2
    sleep 3
done
