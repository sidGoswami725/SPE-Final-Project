# Contributing

This is a two-person project. Every change reaches `main` through a pull request, and each of us commits with our
**own** GitHub account and Git identity. Never commit on someone else's behalf or alter author information.

## One-time setup

```bash
git clone https://github.com/sidGoswami725/SPE-Final-Project.git
cd SPE-Final-Project

# Check your identity is your own before the first commit
git config user.name
git config user.email
```

Use **Python 3.11** for all Python work (see `.python-version`). Library versions are pinned exactly, because a model
trained with one scikit-learn/XGBoost version must be loaded by the same version at inference time.

## Branch and pull-request workflow

`main` is protected: no direct pushes. Every push to `main` triggers the Jenkins pipeline, which deploys.

1. Update your local `main`: `git switch main && git pull`
2. Create a branch with a prefix:

   | Prefix | Use for |
   |---|---|
   | `feat/` | new functionality (`feat/replay-endpoint`) |
   | `fix/` | bug fixes |
   | `ml/` | data, features, training, model bundles |
   | `infra/` | Jenkins, Docker, Ansible, Kubernetes, Vault, ELK |
   | `docs/` | documentation only |
   | `chore/` | tooling, dependencies, housekeeping |

3. Commit in small, logical steps. Messages follow [Conventional Commits](https://www.conventionalcommits.org/):
   `feat(api): add /predict endpoint`, `fix(features): count legal deliveries only`, `infra(k8s): add HPA`.
4. Push the branch and open a PR. Fill in the template.
5. The other person reviews. Merge with **squash** or **merge commit**. Do not rewrite shared history.
6. Delete the branch after merging.

## Which machine does what

| Machine | Role |
|---|---|
| Windows PC (Jenkins controller, WSL2 agent, Docker Desktop Kubernetes) | Development, CI/CD, deployment. **No model training here.** |
| Remote Linux PC | Dataset download/processing, model training, experimentation, evaluation. |
| MacBook Air M1 | Independent development. |

**Docker images.** Only Jenkins builds and pushes images to Docker Hub (amd64, on the Windows PC). Local images on
the M1 are arm64 and are for development only. Never push them.

**Model bundles.** Train a candidate on the remote machine (`ml/train_candidate.py`) and promote it with
`ml/promote.py`, which adds it to `models/` only if it passes the quality gate. Commit the bundle and
`models/champion.json` on an `ml/` branch and open a PR. Jenkins re-runs the gate on `main` before anything is
built or deployed (`ml/README.md`).

## Secrets

- Never commit API keys, passwords, tokens, kubeconfigs, Vault unseal keys or `.env` files.
- Secrets live in HashiCorp Vault (and Jenkins credentials during early setup).
- Commit `.env.example` files with placeholder values only.
- If a secret is committed by mistake, tell the other person immediately and **rotate the secret**. Deleting the
  commit is not enough on a public repository.

## Line endings

`.gitattributes` forces LF line endings. Do not override it. CRLF line endings break shell scripts and
Dockerfiles inside Linux containers.

## Raw data

Raw Cricsheet data is never committed. It is downloaded by script, verified against the checksum in
`data/manifest.yaml`, and kept on the training machine. Only small fixtures (`data/fixtures/`) and the frozen
evaluation set (`data/eval/`) are tracked.
