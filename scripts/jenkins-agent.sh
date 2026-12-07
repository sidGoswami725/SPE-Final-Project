#!/usr/bin/env bash
# Start the Jenkins inbound agent "wsl2-agent" in WSL2, as root, in the foreground (docs/jenkins.md).
#
#   bash scripts/jenkins-agent.sh
#
# The agent connects to the Windows Jenkins controller over WebSocket. By default it uses the Windows
# host's address on the WSL virtual network (the WSL default gateway, e.g. http://192.168.192.1:8081/),
# which can change after a reboot, so it is looked up on every start. Override with JENKINS_URL.
#
# The agent secret (Jenkins > Manage Jenkins > Nodes > wsl2-agent) is read by agent.jar from a root-only
# file ("-secret @file"): it is never in this script, in the process list or in the output.
#
# Variables (all optional):
#   JENKINS_URL        controller URL                  default http://<WSL default gateway>:8081/
#   AGENT_NAME         Jenkins node name               default wsl2-agent
#   AGENT_DIR          agent work directory            default /root/jenkins-agent
#   SECRET_FILE        file holding the agent secret   default /root/.config/jenkins/wsl2-agent.secret
#   REFRESH_AGENT_JAR  1 = download agent.jar from the controller first (after a Jenkins upgrade)
set -euo pipefail

die() { echo "jenkins-agent: $*" >&2; exit 1; }

AGENT_NAME="${AGENT_NAME:-wsl2-agent}"
AGENT_DIR="${AGENT_DIR:-/root/jenkins-agent}"
SECRET_FILE="${SECRET_FILE:-/root/.config/jenkins/wsl2-agent.secret}"

# The pipeline needs root's Docker access, kubeconfig, Ansible virtualenv and SIMULATION_SECRET file.
[ "$(id -u)" -eq 0 ] || die "run as root (wsl -d Ubuntu-22.04 -u root)"

if [ -z "${JENKINS_URL:-}" ]; then
    host="$(ip route show default | awk '{print $3; exit}')"
    [ -n "$host" ] || die "cannot find the WSL default gateway; set JENKINS_URL"
    JENKINS_URL="http://${host}:8081/"
fi

[ -f "$SECRET_FILE" ] || die "missing $SECRET_FILE (see docs/jenkins.md, 'Starting Jenkins and the agent')"
[ "$(stat -c %u "$SECRET_FILE")" -eq 0 ] || die "$SECRET_FILE must be owned by root"
case "$(stat -c %a "$SECRET_FILE")" in
    600|400) ;;
    *) die "$SECRET_FILE must be readable only by root (chmod 600 $SECRET_FILE)" ;;
esac
[ -s "$SECRET_FILE" ] || die "$SECRET_FILE is empty"

mkdir -p "$AGENT_DIR"
cd "$AGENT_DIR"
if [ ! -f agent.jar ] || [ "${REFRESH_AGENT_JAR:-0}" = "1" ]; then
    echo "Downloading agent.jar from ${JENKINS_URL%/}/jnlpJars/agent.jar"
    curl -fsS -o agent.jar.tmp "${JENKINS_URL%/}/jnlpJars/agent.jar"
    mv agent.jar.tmp agent.jar
fi

echo "Connecting agent '$AGENT_NAME' to $JENKINS_URL over WebSocket (work dir $AGENT_DIR); Ctrl-C stops it"
exec java -jar agent.jar -url "$JENKINS_URL" -name "$AGENT_NAME" -secret "@$SECRET_FILE" \
    -webSocket -workDir "$AGENT_DIR"
