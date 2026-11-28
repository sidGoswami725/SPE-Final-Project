// IPL Live Win Predictor — CI/CD pipeline
//
// Flow: checkout → backend tests (in Docker) → runtime image build → (optional) Docker Hub push
// Runs entirely on the WSL2 Linux agent; nothing executes on the Windows controller.
// Secrets come only from the Jenkins credential store; none are hardcoded here.

pipeline {
    agent { label 'wsl2' }

    options {
        timestamps()
        disableConcurrentBuilds()
        buildDiscarder(logRotator(numToKeepStr: '20'))
        timeout(time: 30, unit: 'MINUTES')
    }

    // "GitHub hook trigger for GITScm polling": a GitHub push webhook starts this job.
    triggers {
        githubPush()
    }

    parameters {
        booleanParam(
            name: 'PUSH_IMAGE',
            defaultValue: false,
            description: 'Push the backend image to Docker Hub. Requires the "dockerhub-credentials" Jenkins credential.'
        )
    }

    environment {
        DOCKERHUB_NAMESPACE = 'sidgoswami725'
        BACKEND_IMAGE       = "${DOCKERHUB_NAMESPACE}/ipl-backend"
        DOCKER_BUILDKIT     = '1'
    }

    stages {
        stage('Checkout') {
            steps {
                checkout scm
                script {
                    env.GIT_COMMIT_FULL = sh(script: 'git rev-parse HEAD', returnStdout: true).trim()
                    env.IMAGE_TAG       = sh(script: 'git rev-parse --short=12 HEAD', returnStdout: true).trim()
                    env.BUILD_TIME      = sh(script: 'date -u +%Y-%m-%dT%H:%M:%SZ', returnStdout: true).trim()
                    env.TEST_IMAGE      = "ipl-backend-test:${env.IMAGE_TAG}-b${env.BUILD_NUMBER}"
                }
                echo "Commit ${env.GIT_COMMIT_FULL} → image ${env.BACKEND_IMAGE}:${env.IMAGE_TAG}"
            }
        }

        stage('Test: backend') {
            steps {
                sh '''
                    set -eu
                    rm -rf reports && mkdir -p reports
                    docker build --target test -t "$TEST_IMAGE" backend
                    # Run as the agent user so the JUnit report is writable/owned by Jenkins
                    docker run --rm \
                        --user "$(id -u):$(id -g)" \
                        -v "$WORKSPACE/reports:/reports" \
                        "$TEST_IMAGE"
                '''
            }
            post {
                always {
                    // allowEmptyResults: if the image build itself fails, keep that as the visible error
                    junit testResults: 'reports/backend-junit.xml', allowEmptyResults: true
                }
            }
        }

        stage('Build: backend image') {
            steps {
                sh '''
                    set -eu
                    docker build --target runtime \
                        --build-arg GIT_COMMIT="$GIT_COMMIT_FULL" \
                        --build-arg BUILD_TIME="$BUILD_TIME" \
                        -t "$BACKEND_IMAGE:$IMAGE_TAG" \
                        backend
                    docker image inspect "$BACKEND_IMAGE:$IMAGE_TAG" --format 'Built {{.RepoTags}} ({{.Size}} bytes), user={{.Config.User}}'
                '''
            }
        }

        stage('Push: Docker Hub') {
            when {
                expression { return params.PUSH_IMAGE }
            }
            steps {
                withCredentials([usernamePassword(
                    credentialsId: 'dockerhub-credentials',
                    usernameVariable: 'DOCKERHUB_USER',
                    passwordVariable: 'DOCKERHUB_TOKEN'
                )]) {
                    // Isolated Docker config: on this WSL agent the default config stores logins in the
                    // Windows credential store (shared with Docker Desktop). A per-build config keeps the
                    // token out of it and is deleted afterwards.
                    sh '''
                        set -eu
                        export DOCKER_CONFIG="$WORKSPACE@tmp/docker-config"
                        rm -rf "$DOCKER_CONFIG" && mkdir -p "$DOCKER_CONFIG"
                        trap 'docker logout >/dev/null 2>&1 || true; rm -rf "$DOCKER_CONFIG"' EXIT
                        printf '%s' "$DOCKERHUB_TOKEN" | docker login --username "$DOCKERHUB_USER" --password-stdin
                        docker push "$BACKEND_IMAGE:$IMAGE_TAG"
                    '''
                }
            }
        }
    }

    post {
        always {
            // Test image is only needed during the build; keep the runtime image for local use.
            sh 'if [ -n "${TEST_IMAGE:-}" ]; then docker image rm -f "$TEST_IMAGE" >/dev/null 2>&1 || true; fi'
        }
        success {
            echo "SUCCESS: ${env.BACKEND_IMAGE}:${env.IMAGE_TAG} built" + (params.PUSH_IMAGE ? ' and pushed to Docker Hub.' : ' (push disabled: PUSH_IMAGE=false).')
        }
        failure {
            echo 'FAILURE: see the first failed stage above (test failures are listed under "Test Result").'
        }
    }
}
