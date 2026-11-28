## What does this PR change?

<!-- One or two sentences. Link the related issue if there is one. -->

## Type

- [ ] Feature
- [ ] Fix
- [ ] ML (data / features / training / model bundle)
- [ ] Infrastructure (Jenkins / Docker / Ansible / Kubernetes / Vault / ELK)
- [ ] Docs / chore

## How was it tested?

<!-- Commands run and what you observed. "It works" is not enough. -->

## Model bundle checklist (ML PRs only)

- [ ] Bundle includes metadata: metrics, feature version, dataset checksum, library versions, Git commit SHA
- [ ] Trained with the pinned library versions
- [ ] Validation metrics (log-loss, Brier score, accuracy) included in the PR description

## Checklist

- [ ] No secrets, tokens, `.env` files or raw data committed
- [ ] Tests added or updated where it makes sense
- [ ] README status table updated if a component now works end-to-end
