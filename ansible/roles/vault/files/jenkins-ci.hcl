# Vault policy "jenkins-ci" for the Jenkins AppRole (docs/vault.md).
# Read-only, exactly the two secrets the pipeline uses. No list, no metadata, no write, nothing else:
# secret/ipl/elk/kibana (Task 8) and every other path are denied.

path "secret/data/ipl/ci/dockerhub" {
  capabilities = ["read"]
}

path "secret/data/ipl/app/simulation" {
  capabilities = ["read"]
}
