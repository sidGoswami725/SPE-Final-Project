// Between-season retraining: train ONE candidate and gate it (job ipl-ml-retrain; docs/jenkins.md,
// "Retraining job"; docs/contracts.md section 7, amendment A11).
//
// Manually triggered; no webhook. Runs on the WSL2 agent inside the git checkout, with an isolated
// Python 3.12.16 managed by uv under TOOLS_DIR (nothing is installed globally). It does not use the Docker
// test image: ml/train_candidate.py records the training commit and whether the tree is clean with git,
// and the image contains neither git nor the repository's .git.
//
// Every step calls the existing ML scripts; no ML logic lives here:
//   scripts/prepare_dataset.py, ml/build_datasets.py, ml/freeze_eval_set.py --verify,
//   ml/train_candidate.py, ml/promote.py --dry-run (the unchanged quality gate).
//
// It never runs ml/promote.py without --dry-run, never writes models/ or models/champion.json, uses no
// credentials (it cannot write to GitHub), builds no image and deploys nothing. Promotion stays a
// separate, human-reviewed change (docs/jenkins.md). The main pipeline (Jenkinsfile) is not affected.

pipeline {
    agent { label 'wsl2' }

    options {
        skipDefaultCheckout(true)
        disableConcurrentBuilds()
        timestamps()
        timeout(time: 45, unit: 'MINUTES')
        buildDiscarder(logRotator(numToKeepStr: '20', artifactNumToKeepStr: '10'))
    }

    parameters {
        string(name: 'GIT_REF', defaultValue: 'feat/retraining-pipeline', trim: true,
               description: 'Branch name or full commit SHA to train from')
        choice(name: 'CANDIDATE_CONFIG',
               choices: ['ml/configs/candidate-lr-2008-2023.yaml', 'ml/configs/candidate-lr.yaml'],
               description: 'Candidate configuration; its eval_set names the frozen gate set (2008-2023 -> validation-v2)')
        string(name: 'REPO_URL', defaultValue: 'https://github.com/sidGoswami725/SPE-Final-Project.git', trim: true,
               description: 'Read-only source repository (public, no credentials). For an unpushed branch: a root-owned repository path on the agent, e.g. a bare mirror under /root (git refuses /mnt/c checkouts owned by the Windows user).')
    }

    environment {
        TOOLS_DIR      = '/root/jenkins-agent/tools/ipl-ml-retrain'   // uv, Python 3.12.16, caches; reused by builds
        UV_VERSION     = '0.13.15'
        PYTHON_VERSION = '3.12.16'     // the champion's training version (backend/Dockerfile, model metadata)
        OUT            = '.ci/retrain' // everything archived; .ci/ is ignored by Git
        PY             = '.ci/venv/bin/python'
        PYTHONDONTWRITEBYTECODE = '1'
    }

    stages {
        stage('Checkout') {
            steps {
                sh '''#!/usr/bin/env bash
                    set -euo pipefail
                    git init -q .
                    git remote set-url origin "$REPO_URL" 2>/dev/null || git remote add origin "$REPO_URL"
                    git fetch -q --no-tags --depth 1 origin "$GIT_REF"
                    git checkout -q --force --detach FETCH_HEAD
                    git clean -q -ffdx
                    git log -1 --format='Checked out %H (%an, %ad): %s'
                '''
                script {
                    env.TRAIN_COMMIT = sh(script: 'git rev-parse HEAD', returnStdout: true).trim()
                    currentBuild.displayName = "#${env.BUILD_NUMBER} ${env.TRAIN_COMMIT.substring(0, 12)}"
                }
            }
        }

        stage('Verify checkout') {
            steps {
                sh '''#!/usr/bin/env bash
                    set -euo pipefail
                    if [ -n "$(git status --porcelain)" ]; then
                        echo "ERROR: the checkout is not clean"; git status --short; exit 1
                    fi
                    for f in "$CANDIDATE_CONFIG" ml/train_candidate.py ml/promote.py ml/quality_gate.py \
                             ml/build_datasets.py ml/freeze_eval_set.py scripts/prepare_dataset.py \
                             data/manifest.yaml models/champion.json; do
                        [ -f "$f" ] || { echo "ERROR: $f is missing at $(git rev-parse --short HEAD)"; exit 1; }
                    done
                    mkdir -p "$OUT/logs"
                    # The champion as committed: compared again after the gate (it must not change).
                    sha256sum models/champion.json models/*/model.joblib models/*/metadata.json > "$OUT/champion-before.sha256"
                    echo "clean checkout $(git rev-parse HEAD); champion files recorded:"; cat "$OUT/champion-before.sha256"
                '''
            }
        }

        stage('Python 3.12.16') {
            steps {
                sh '''#!/usr/bin/env bash
                    set -euo pipefail
                    export UV_CACHE_DIR="$TOOLS_DIR/cache" UV_PYTHON_INSTALL_DIR="$TOOLS_DIR/python" UV_NO_CONFIG=1
                    UV="$TOOLS_DIR/uv-$UV_VERSION/bin/uv"
                    if [ ! -x "$UV" ]; then          # first build only: uv in its own venv (system Python untouched)
                        python3 -m venv "$TOOLS_DIR/uv-$UV_VERSION"
                        "$TOOLS_DIR/uv-$UV_VERSION/bin/pip" install -q --disable-pip-version-check "uv==$UV_VERSION"
                    fi
                    "$UV" --version
                    "$UV" python install "$PYTHON_VERSION" --no-bin          # no-op once installed; no PATH shims
                    "$UV" venv -q --python "$("$UV" python find --managed-python "$PYTHON_VERSION")" .ci/venv
                    # The training libraries as on the ML machine: ipl_core[ml] pins numpy, pandas, scikit-learn
                    # and joblib exactly (the versions load_bundle() requires).
                    "$UV" pip install -q --python "$PY" "./ipl_core[ml]"
                    "$PY" -c "import sys; v = sys.version.split()[0]; print('python', v); sys.exit(v != '$PYTHON_VERSION')"
                    "$UV" pip freeze --python "$PY" > "$OUT/environment.txt"
                    grep -E '^(numpy|pandas|scikit-learn|joblib|pyyaml|ipl-core)==' "$OUT/environment.txt"
                '''
            }
        }

        stage('Build dataset') {
            steps {
                sh '''#!/usr/bin/env bash
                    set -euo pipefail
                    # The recorded snapshot (committed in data/snapshots/) at its manifest path, as in the CI test image.
                    archive=$("$PY" -c "import yaml; print(yaml.safe_load(open('data/manifest.yaml'))['archive']['path'])")
                    mkdir -p "$(dirname "$archive")"
                    cp "data/snapshots/$(basename "$archive")" "$archive"
                    "$PY" -I scripts/prepare_dataset.py --manifest data/manifest.yaml --archive-dir data/snapshots \
                        --out "$(dirname "$archive")/ipl_json" 2>&1 | tee "$OUT/logs/prepare-dataset.log"
                    "$PY" ml/build_datasets.py 2>&1 | tee "$OUT/logs/build-datasets.log"
                    # build_datasets.py also rewrites the tracked ml/reports/dataset-report.md: it must come out
                    # byte-identical, otherwise the build is not the recorded one (and the tree would be dirty).
                    if [ -n "$(git status --porcelain)" ]; then
                        echo "ERROR: the dataset build changed tracked files"; git status --short; exit 1
                    fi
                    cp data/processed/states-v2/manifest.json "$OUT/dataset-manifest.json"
                '''
            }
        }

        stage('Verify evaluation set') {
            steps {
                sh '''#!/usr/bin/env bash
                    set -euo pipefail
                    "$PY" - "$CANDIDATE_CONFIG" > "$OUT/eval-set.txt" <<'PY'
import sys, pathlib, yaml
print(pathlib.PurePosixPath(yaml.safe_load(open(sys.argv[1]))["eval_set"]).name)
PY
                    EVAL_SET=$(cat "$OUT/eval-set.txt")
                    echo "frozen gate set named by $CANDIDATE_CONFIG: $EVAL_SET"
                    "$PY" ml/freeze_eval_set.py --name "$EVAL_SET" --verify 2>&1 | tee "$OUT/logs/eval-set-verify.log"
                    cp "data/eval/$EVAL_SET/manifest.json" "$OUT/eval-set-manifest.json"
                '''
                script {
                    env.EVAL_SET = readFile("${env.OUT}/eval-set.txt").trim()
                }
            }
        }

        stage('Train candidate') {
            steps {
                sh '''#!/usr/bin/env bash
                    set -euo pipefail
                    "$PY" ml/train_candidate.py --config "$CANDIDATE_CONFIG" 2>&1 | tee "$OUT/logs/train-candidate.log"
                    n=$(find ml/outputs/candidates -mindepth 1 -maxdepth 1 -type d | wc -l)
                    [ "$n" -eq 1 ] || { echo "ERROR: expected one staged candidate, found $n"; exit 1; }
                    CAND=$(find ml/outputs/candidates -mindepth 1 -maxdepth 1 -type d)
                    echo "$CAND" > "$OUT/candidate-dir.txt"
                    # Provenance recorded by train_candidate.py: this commit, clean tree.
                    "$PY" - "$CAND/metadata.json" "$TRAIN_COMMIT" <<'PY'
import json, sys
meta = json.load(open(sys.argv[1]))
rep = meta["reproducibility"]
print("candidate", meta["version"], "seasons", meta["training"]["seasons"],
      "matches", meta["training"]["matches"], "commit", rep["training_commit"], "code_dirty", rep["code_dirty"])
if rep["training_commit"] != sys.argv[2] or rep["code_dirty"] is not False:
    sys.exit("ERROR: the candidate was not trained from the clean checkout " + sys.argv[2])
PY
                '''
            }
        }

        stage('Quality gate') {
            steps {
                script {
                    // ml/promote.py --dry-run: the unchanged gate on the configured frozen set; writes the report
                    // only. Exit codes (ml/promote.py): 0 would promote, 1 rejected, 2 error, 3 inconclusive pass
                    // that needs explicit human approval.
                    int rc = sh(returnStatus: true, script: '''#!/usr/bin/env bash
                        set -uo pipefail
                        CAND=$(cat "$OUT/candidate-dir.txt")
                        "$PY" ml/promote.py "$CAND" --eval-set "$EVAL_SET" --dry-run --report "$OUT/gate-report.json" \
                            2>&1 | tee "$OUT/logs/quality-gate.log"
                    ''')
                    writeFile file: "${env.OUT}/gate-exit-code.txt", text: "${rc}\n"
                    sh '''#!/usr/bin/env bash
                        set -euo pipefail
                        CAND=$(cat "$OUT/candidate-dir.txt")
                        # Nothing may have changed: tracked tree clean, champion files byte-identical.
                        if [ -n "$(git status --porcelain)" ]; then
                            echo "ERROR: tracked files changed during the run"; git status --short; exit 1
                        fi
                        sha256sum -c --quiet "$OUT/champion-before.sha256"
                        echo "champion unchanged: models/ and models/champion.json are byte-identical to the checkout"
                        mkdir -p "$OUT/candidate"
                        cp "$CAND"/* "$OUT/candidate/"
                        archive=$("$PY" -c "import yaml; print(yaml.safe_load(open('data/manifest.yaml'))['archive']['path'])")
                        { sha256sum "$OUT"/candidate/* "$OUT/dataset-manifest.json" "$OUT/eval-set-manifest.json" "$archive" \
                                    models/champion.json
                          [ -f "$OUT/gate-report.json" ] && sha256sum "$OUT/gate-report.json"; true; } > "$OUT/checksums.sha256"
                        "$PY" - <<'PY'
import json, os
out = os.environ["OUT"]
meta = json.load(open(os.path.join(out, "candidate", "metadata.json")))
eval_manifest = json.load(open(os.path.join(out, "eval-set-manifest.json")))
summary = {
    "jenkins_build": os.environ.get("BUILD_TAG"),
    "commit": os.environ["TRAIN_COMMIT"], "git_ref": os.environ["GIT_REF"],
    "config": os.environ["CANDIDATE_CONFIG"],
    "candidate": {"version": meta["version"], "training_seasons": meta["training"]["seasons"],
                  "matches": meta["training"]["matches"], "states": meta["training"].get("states"),
                  "training_commit": meta["reproducibility"]["training_commit"],
                  "code_dirty": meta["reproducibility"]["code_dirty"], "model_sha256": meta["model_sha256"]},
    "eval_set": {"name": eval_manifest["eval_set"], "checksum": eval_manifest["set_checksum"]},
    "gate_exit_code": int(open(os.path.join(out, "gate-exit-code.txt")).read()),
}
report_path = os.path.join(out, "gate-report.json")
if os.path.exists(report_path):
    r = json.load(open(report_path))
    summary["gate"] = {k: r.get(k) for k in ("mode", "result", "outcome", "label", "requires_human_approval")}
    mw = {who: r.get("metrics", {}).get(who, {}).get("match_weighted") for who in ("candidate", "champion")}
    summary["metrics_match_weighted"] = mw
    summary["primary"] = r.get("primary")
    print("gate:", r.get("label"))
    for who in ("champion", "candidate"):
        print(f"  {who:9s}", mw[who])
    for metric, p in (r.get("primary") or {}).items():
        print(f"  {metric}: difference {p['difference']:+.5f}, 95% CI [{p['ci95'][0]:+.5f}, {p['ci95'][1]:+.5f}],"
              f" margin {p['margin']}, {p['classification']}")
json.dump(summary, open(os.path.join(out, "summary.json"), "w"), indent=2)
PY
                    '''
                    if (rc == 0) {
                        currentBuild.description = "eligible for human-reviewed promotion (not promoted)"
                        echo 'GATE PASSED. Nothing was promoted: promotion is a separate, human-reviewed change (docs/jenkins.md).'
                    } else if (rc == 3) {
                        currentBuild.description = 'passed (inconclusive): needs explicit human approval; not promoted'
                        unstable('Quality gate: passed (inconclusive). Promotion needs explicit human approval '
                                 + '(ml/promote.py --accept-inconclusive) and a reviewed PR; nothing was promoted.')
                    } else if (rc == 1) {
                        currentBuild.description = 'REJECTED by the quality gate; not promoted'
                        error('Quality gate REJECTED the candidate (see gate-report.json). Nothing was promoted.')
                    } else {
                        currentBuild.description = "quality gate error (exit ${rc}); not promoted"
                        error("Quality gate could not decide (exit ${rc}). Nothing was promoted.")
                    }
                }
            }
        }
    }

    post {
        always {
            archiveArtifacts artifacts: '.ci/retrain/**', allowEmptyArchive: true, fingerprint: true
        }
    }
}
