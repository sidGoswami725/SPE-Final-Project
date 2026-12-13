// Secret-source check for the Jenkins pipeline (docs/vault.md, "Verify from Jenkins").
//
// Run as a separate Pipeline job (ipl-vault-check), once with SECRETS_FROM=vault and once with
// SECRETS_FROM=jenkins. It reads the same secrets the root Jenkinsfile reads, with the same helpers, and:
//   1. logs in to Docker Hub with them (separate Docker config, logout afterwards; nothing is pushed)
//   2. compares the SHA-256 of SIMULATION_SECRET with the hash recorded on the running backend
//   3. (vault only) confirms that the AppRole cannot read secret/ipl/elk/kibana
// It builds, publishes and deploys nothing. Secret values are masked by Jenkins and never echoed.
//
// The helper methods are copies of the ones in the root Jenkinsfile; keep them identical.

def withDockerHubSecrets(Closure body) {
    if (secretsFromVault()) {
        withVault(configuration: vaultConfiguration(),
                  vaultSecrets: [[path: 'secret/ipl/ci/dockerhub', engineVersion: 2,
                                  secretValues: [[envVar: 'DOCKERHUB_USER', vaultKey: 'username'],
                                                 [envVar: 'DOCKERHUB_TOKEN', vaultKey: 'token']]]]) {
            body()
        }
    } else {
        withCredentials([usernamePassword(credentialsId: 'dockerhub-credentials',
                                          usernameVariable: 'DOCKERHUB_USER',
                                          passwordVariable: 'DOCKERHUB_TOKEN')]) {
            body()
        }
    }
}

def withSimulationSecret(Closure body) {
    if (secretsFromVault()) {
        withVault(configuration: vaultConfiguration(),
                  vaultSecrets: [[path: 'secret/ipl/app/simulation', engineVersion: 2,
                                  secretValues: [[envVar: 'SIMULATION_SECRET', vaultKey: 'SIMULATION_SECRET']]]]) {
            body()
        }
    } else {
        withCredentials([string(credentialsId: 'ipl-simulation-secret', variable: 'SIMULATION_SECRET')]) {
            body()
        }
    }
}

def secretsFromVault() {
    return (params.SECRETS_FROM ?: 'jenkins') == 'vault'
}

def vaultConfiguration() {
    return [vaultUrl: env.VAULT_URL, vaultCredentialId: 'vault-approle', engineVersion: 2, timeout: 30]
}

pipeline {
    agent { label 'wsl2 && docker && k8s' }

    options {
        timestamps()
        timeout(time: 10, unit: 'MINUTES')
        buildDiscarder(logRotator(numToKeepStr: '10'))
    }

    parameters {
        choice(name: 'SECRETS_FROM', choices: ['vault', 'jenkins'], description: 'Secret source to check')
    }

    environment {
        VAULT_URL     = 'http://127.0.0.1:8200'
        K8S_CONTEXT   = 'docker-desktop'
        K8S_NAMESPACE = 'ipl'
    }

    stages {
        stage('Docker Hub login (no push)') {
            steps {
                script { withDockerHubSecrets {
                    sh '''#!/usr/bin/env bash
                        set -euo pipefail
                        export DOCKER_CONFIG="$WORKSPACE@tmp/vault-check-docker"
                        rm -rf "$DOCKER_CONFIG"
                        mkdir -p -m 700 "$DOCKER_CONFIG"
                        trap 'docker logout >/dev/null 2>&1 || true; rm -rf "$DOCKER_CONFIG"' EXIT
                        if [ -z "${DOCKERHUB_USER:-}" ] || [ -z "${DOCKERHUB_TOKEN:-}" ]; then
                            echo "ERROR: Docker Hub user or token is empty (source: $SECRETS_FROM)" >&2
                            exit 1
                        fi
                        printf '%s' "$DOCKERHUB_TOKEN" | docker login --username "$DOCKERHUB_USER" --password-stdin >/dev/null
                        echo "Docker Hub login with the $SECRETS_FROM secrets: OK (nothing pushed)"
                    '''
                } }
            }
        }

        stage('SIMULATION_SECRET matches the running backend') {
            steps {
                script { withSimulationSecret {
                    sh '''#!/usr/bin/env bash
                        set -euo pipefail
                        deployed=$(kubectl --context "$K8S_CONTEXT" -n "$K8S_NAMESPACE" get deployment ipl-backend -o jsonpath='{.spec.template.metadata.annotations.ipl-win-predictor/simulation-secret-sha256}')
                        candidate=$(python3 -c 'import hashlib, os; print(hashlib.sha256(os.environ["SIMULATION_SECRET"].encode()).hexdigest())')
                        if [ -n "$deployed" ] && [ "$deployed" = "$candidate" ]; then
                            echo "SIMULATION_SECRET from $SECRETS_FROM matches the running backend"
                        else
                            echo "ERROR: SIMULATION_SECRET from $SECRETS_FROM does not match the running backend" >&2
                            exit 1
                        fi
                    '''
                } }
            }
        }

        stage('Unrelated secret is denied') {
            when { expression { secretsFromVault() } }
            steps {
                script {
                    // Vault answers 403 for a path the policy does not cover, whether or not it exists.
                    def outcome = 'readable'
                    try {
                        withVault(configuration: vaultConfiguration(),
                                  vaultSecrets: [[path: 'secret/ipl/elk/kibana', engineVersion: 2,
                                                  secretValues: [[envVar: 'UNRELATED', vaultKey: 'password']]]]) {
                            outcome = 'readable'
                        }
                    } catch (err) {
                        def msg = (err.getMessage() ?: '').toLowerCase()
                        outcome = (msg.contains('access denied to vault path') || msg.contains('403') || msg.contains('permission denied')) ? 'denied' : 'error'
                    }
                    if (outcome == 'denied') {
                        echo 'secret/ipl/elk/kibana: HTTP 403 permission denied, as expected'
                    } else if (outcome == 'readable') {
                        error 'secret/ipl/elk/kibana is readable by the Jenkins AppRole: the policy is too broad'
                    } else {
                        error 'secret/ipl/elk/kibana: the request failed for another reason (not a 403); denial not confirmed'
                    }
                }
            }
        }
    }
}
