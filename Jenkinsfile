// IPL Live Win Predictor - CI/CD pipeline (docs/jenkins.md)
//
//   Checkout main -> Test (backend + frontend in parallel, JUnit) -> MLOps quality gate
//   -> Build runtime images -> Publish to Docker Hub (immutable commit-SHA tags) -> Deploy with Ansible
//
// Everything runs on the WSL2 agent: the Docker Desktop engine, kubectl (context docker-desktop) and the
// Ansible virtualenv. Deployment, rollout verification, smoke tests and automatic rollback are done by
// ansible/playbooks/deploy.yml (docs/kubernetes.md); this file does not repeat those checks.
//
// Secrets, from the source chosen with the SECRETS_FROM build parameter (default: jenkins):
//   jenkins  Jenkins credential store:
//              dockerhub-credentials  Username with password  Docker Hub user + access token (read/write)
//              ipl-simulation-secret  Secret text             SIMULATION_SECRET, the value the cluster already uses
//   vault    HashiCorp Vault KV v2 (docs/vault.md) through the AppRole credential 'vault-approle'
//            (policy jenkins-ci: read-only on exactly these two secrets):
//              secret/ipl/ci/dockerhub    username, token     -> DOCKERHUB_USER, DOCKERHUB_TOKEN
//              secret/ipl/app/simulation  SIMULATION_SECRET   -> SIMULATION_SECRET
// Both bind the same environment variables, masked in the console log, so the shell steps are identical.
//
// Checkout: the controller runs on Windows and its Git tool is git.exe, so the default checkout is
// skipped and the agent checks out with its own Linux git.
//
// Every shell step starts with a bash shebang (Jenkins would otherwise use /bin/sh, which is dash).

// Docker Hub user and token for the body (DOCKERHUB_USER, DOCKERHUB_TOKEN).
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

// SIMULATION_SECRET for the body.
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

// Builds started by the GitHub webhook use the parameter's default (jenkins).
def secretsFromVault() {
    return (params.SECRETS_FROM ?: 'jenkins') == 'vault'
}

// The controller reads the secrets (Vault plugin), so VAULT_URL is the address on the Windows host: the
// localhost-only port-forward (scripts/vault-port-forward.sh). The AppRole token is short-lived (20 min).
def vaultConfiguration() {
    return [vaultUrl: env.VAULT_URL, vaultCredentialId: 'vault-approle', engineVersion: 2, timeout: 30]
}

pipeline {
    agent { label 'wsl2 && docker && ansible && k8s' }

    options {
        skipDefaultCheckout(true)
        disableConcurrentBuilds()     // one deployment at a time
        timestamps()
        timeout(time: 60, unit: 'MINUTES')
        buildDiscarder(logRotator(numToKeepStr: '20'))
    }

    triggers {
        githubPush()                  // GitHub push webhook
    }

    parameters {
        choice(name: 'SECRETS_FROM', choices: ['jenkins', 'vault'],
               description: 'Where Docker Hub and SIMULATION_SECRET come from: jenkins = Jenkins credentials (default), vault = HashiCorp Vault via AppRole (docs/vault.md)')
    }

    environment {
        REPO_URL         = 'https://github.com/sidGoswami725/SPE-Final-Project.git'
        BRANCH           = 'main'
        IMAGE_NAMESPACE  = 'sidgoswami725'
        ANSIBLE_PLAYBOOK = '/root/.venvs/spe-ansible/bin/ansible-playbook'
        K8S_CONTEXT      = 'docker-desktop'
        K8S_NAMESPACE    = 'ipl'
        CI_DIR           = '.ci'      // reports and build records; ignored by Git (.gitignore)
        VAULT_URL        = 'http://127.0.0.1:8200'   // used only with SECRETS_FROM=vault
    }

    stages {
        stage('Checkout') {
            steps {
                sh '''#!/usr/bin/env bash
                    set -euo pipefail
                    git init -q .
                    git remote set-url origin "$REPO_URL" 2>/dev/null || git remote add origin "$REPO_URL"
                    git fetch -q --no-tags --prune --depth 1 origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"
                    git checkout -q --force --detach "refs/remotes/origin/$BRANCH"
                    git clean -q -ffdx
                    git log -1 --format='Checked out %H (%an, %ad): %s'
                '''
                script {
                    env.GIT_COMMIT_FULL = sh(script: 'git rev-parse HEAD', returnStdout: true).trim()
                    env.IMAGE_TAG = env.GIT_COMMIT_FULL.substring(0, 12)
                    currentBuild.displayName = "#${env.BUILD_NUMBER} ${env.IMAGE_TAG}"
                }
                echo "Commit ${env.GIT_COMMIT_FULL} -> image tag ${env.IMAGE_TAG}"
            }
        }

        stage('Test') {
            parallel {
                stage('Backend tests') {
                    steps {
                        // backend/Dockerfile target "test": pytest for ipl_core, backend and ml;
                        // build context is the repository root; JUnit report -> /reports/python-junit.xml
                        sh '''#!/usr/bin/env bash
                            set -euxo pipefail
                            mkdir -p "$CI_DIR/reports"
                            docker build --progress=plain -f backend/Dockerfile --target test -t "ipl-backend-test:$IMAGE_TAG" .
                            docker run --rm -v "$WORKSPACE/$CI_DIR/reports:/reports" "ipl-backend-test:$IMAGE_TAG"
                        '''
                    }
                }
                stage('Frontend tests') {
                    steps {
                        // frontend/Dockerfile target "build" (dependencies + sources), then the same
                        // npm scripts as its "test" target (vitest + tsc type check), with a JUnit report
                        sh '''#!/usr/bin/env bash
                            set -euxo pipefail
                            mkdir -p "$CI_DIR/reports"
                            docker build --progress=plain --target build -t "ipl-frontend-test:$IMAGE_TAG" frontend
                            docker run --rm -e NO_COLOR=1 -v "$WORKSPACE/$CI_DIR/reports:/reports" "ipl-frontend-test:$IMAGE_TAG" sh -c 'npm test -- --reporter=default --reporter=junit --outputFile.junit=/reports/frontend-junit.xml && npm run typecheck'
                        '''
                    }
                }
            }
            post {
                always {
                    junit testResults: '.ci/reports/python-junit.xml, .ci/reports/frontend-junit.xml'
                }
            }
        }

        stage('Quality gate') {
            steps {
                // ml/quality_gate.py --check-champion in the backend test image built above (ipl_core,
                // ml/, models/ and the frozen 2023 set data/eval/validation-v1): the champion named by
                // models/champion.json must load and pass the gate that admitted it (docs/contracts.md
                // section 7). Exit 1 (failed) or 2 (invalid set or bundle) stops the build here: nothing is
                // built, published or deployed, and the running champion keeps serving. Read-only.
                sh '''#!/usr/bin/env bash
                    set -euxo pipefail
                    mkdir -p "$CI_DIR/reports"
                    docker run --rm -v "$WORKSPACE/$CI_DIR/reports:/reports" "ipl-backend-test:$IMAGE_TAG" \
                        python ml/quality_gate.py --check-champion --report /reports/quality-gate.json
                '''
            }
            post {
                always {
                    archiveArtifacts artifacts: '.ci/reports/quality-gate.json', allowEmptyArchive: true
                }
            }
        }

        stage('Build images') {
            steps {
                // scripts/build-images.sh: runtime targets, tagged <namespace>/ipl-*:<12-char SHA> only
                // (TAG_LATEST and PUSH unset), refuses a dirty working tree
                sh '''#!/usr/bin/env bash
                    set -euxo pipefail
                    env -u TAG_LATEST -u PUSH -u ALLOW_DIRTY IMAGE_NAMESPACE="$IMAGE_NAMESPACE" scripts/build-images.sh
                    for repo in ipl-backend ipl-frontend; do
                        image="$IMAGE_NAMESPACE/$repo:$IMAGE_TAG"
                        revision=$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image")
                        if [ "$revision" != "$GIT_COMMIT_FULL" ]; then
                            echo "ERROR: $image has revision label '$revision', expected $GIT_COMMIT_FULL" >&2
                            exit 1
                        fi
                    done
                    echo "Both images carry org.opencontainers.image.revision=$GIT_COMMIT_FULL"
                '''
            }
        }

        stage('Publish to Docker Hub') {
            steps {
                script { withDockerHubSecrets {
                    // No command tracing here. The token goes to docker login on stdin (printf is a shell
                    // builtin, so it never appears in a process argument list). The login is stored in a
                    // per-build Docker config, deleted in post.
                    sh '''#!/usr/bin/env bash
                        set -euo pipefail
                        export DOCKER_CONFIG="$WORKSPACE@tmp/docker-config"
                        rm -rf "$DOCKER_CONFIG"
                        mkdir -p -m 700 "$DOCKER_CONFIG"
                        printf '%s' "$DOCKERHUB_TOKEN" | docker login --username "$DOCKERHUB_USER" --password-stdin
                        : > "$CI_DIR/image-digests.txt"
                        for repo in ipl-backend ipl-frontend; do
                            image="$IMAGE_NAMESPACE/$repo:$IMAGE_TAG"
                            status=$(curl -s -o /dev/null -w '%{http_code}' "https://hub.docker.com/v2/namespaces/$IMAGE_NAMESPACE/repositories/$repo/tags/$IMAGE_TAG")
                            if [ "$status" = "404" ] && docker buildx imagetools inspect "docker.io/$image" >/dev/null 2>&1; then
                                echo "ERROR: $image exists but is not public; deploy.yml needs public repositories" >&2
                                exit 1
                            fi
                            case "$status" in
                                404)
                                    echo "$image is not on Docker Hub yet: pushing"
                                    docker push "$image"
                                    ;;
                                200)
                                    # immutable tags: never overwrite; use the published image instead
                                    echo "$image is already on Docker Hub: not overwriting, pulling and verifying it"
                                    docker pull "$image"
                                    revision=$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image")
                                    if [ "$revision" != "$GIT_COMMIT_FULL" ]; then
                                        echo "ERROR: published $image has revision label '$revision', expected $GIT_COMMIT_FULL" >&2
                                        exit 1
                                    fi
                                    ;;
                                *)
                                    echo "ERROR: Docker Hub tag lookup for $image returned HTTP $status" >&2
                                    exit 1
                                    ;;
                            esac
                            digest=$(docker buildx imagetools inspect --format '{{ .Manifest.Digest }}' "docker.io/$image")
                            echo "docker.io/$image@$digest" | tee -a "$CI_DIR/image-digests.txt"
                        done
                    '''
                } }
            }
        }

        stage('Deploy to Kubernetes') {
            steps {
                script { withSimulationSecret {
                    // Jenkins never rotates the secret: the credential must hash to the value the running
                    // backend uses (annotation written by Ansible). Only "matches"/"differs" is printed.
                    // deploy.yml reads SIMULATION_SECRET from the environment, checks both images on
                    // Docker Hub, deploys, verifies the rollout, runs the smoke tests and rolls back
                    // (and fails) if anything goes wrong. The smoke test also requires /version to report
                    // the champion named by models/champion.json of this commit (the one the gate checked).
                    sh '''#!/usr/bin/env bash
                        set -euo pipefail
                        deployed=$(kubectl --context "$K8S_CONTEXT" -n "$K8S_NAMESPACE" get deployment ipl-backend --ignore-not-found -o jsonpath='{.spec.template.metadata.annotations.ipl-win-predictor/simulation-secret-sha256}')
                        candidate=$(python3 -c 'import hashlib, os; print(hashlib.sha256(os.environ["SIMULATION_SECRET"].encode()).hexdigest())')
                        if [ -z "$deployed" ]; then
                            echo "No running backend with a recorded secret hash: secret check skipped (first deployment)"
                        elif [ "$deployed" = "$candidate" ]; then
                            echo "SIMULATION_SECRET (from ${SECRETS_FROM:-jenkins}) matches the secret the running backend uses"
                        else
                            echo "ERROR: SIMULATION_SECRET (from ${SECRETS_FROM:-jenkins}) differs from the secret the running backend uses. Jenkins does not rotate it; correct the credential or the Vault secret (docs/jenkins.md, docs/vault.md)." >&2
                            exit 1
                        fi
                        expected_model=$(python3 -c 'import json; print(json.load(open("models/champion.json"))["version"])')
                        echo "Expected champion model: $expected_model"
                        export ANSIBLE_CONFIG="$WORKSPACE/ansible/ansible.cfg"
                        "$ANSIBLE_PLAYBOOK" ansible/playbooks/deploy.yml -e app_image_tag="$IMAGE_TAG" -e app_build_number="$BUILD_NUMBER" -e image_source=registry -e smoke_expected_model_version="$expected_model"
                    '''
                } }
            }
        }
    }

    post {
        always {
            script {
                if (env.WORKSPACE) {
                    sh '''#!/usr/bin/env bash
                        export DOCKER_CONFIG="$WORKSPACE@tmp/docker-config"
                        if [ -d "$DOCKER_CONFIG" ]; then
                            docker logout >/dev/null 2>&1 || true
                            rm -rf "$DOCKER_CONFIG"
                        fi
                        if [ -n "${IMAGE_TAG:-}" ]; then
                            docker image rm "ipl-backend-test:$IMAGE_TAG" "ipl-frontend-test:$IMAGE_TAG" >/dev/null 2>&1 || true
                        fi
                    '''
                    archiveArtifacts artifacts: '.ci/image-digests.txt', allowEmptyArchive: true
                }
            }
        }
        success {
            script {
                currentBuild.description = "deployed ${env.IMAGE_NAMESPACE}/ipl-backend and ipl-frontend :${env.IMAGE_TAG}"
            }
        }
        failure {
            echo 'FAILED: see the first failed stage. Nothing is published if tests or the build fail, nothing is deployed if publishing fails; a failed deployment is rolled back by Ansible (its last lines say whether the rollback was verified).'
        }
    }
}
