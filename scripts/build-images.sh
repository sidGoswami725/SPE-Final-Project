#!/usr/bin/env bash
# Build the backend and frontend images, tagged with the 12-character Git commit SHA (immutable),
# optionally also :latest, and optionally push them. Run from anywhere inside the repository
# (WSL, Linux or Git Bash).
#
#   scripts/build-images.sh                                   # local images ipl-backend:<sha12>, ipl-frontend:<sha12>
#   IMAGE_NAMESPACE=<docker-hub-user> TAG_LATEST=1 PUSH=1 scripts/build-images.sh
#
# Variables:
#   IMAGE_NAMESPACE  Docker Hub namespace (user or organisation). Empty = local names only.
#   TAG_LATEST=1     also tag :latest (a convenience pointer; deployments use the SHA tag)
#   PUSH=1           push the tags (requires IMAGE_NAMESPACE and a prior `docker login`)
#   ALLOW_DIRTY=1    build despite uncommitted changes (the tag then does NOT identify the code;
#                    never push such images)
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

if [[ -n "$(git status --porcelain)" && "${ALLOW_DIRTY:-0}" != "1" ]]; then
  echo "ERROR: uncommitted changes; a commit-SHA tag must identify committed code (ALLOW_DIRTY=1 to override)" >&2
  exit 1
fi
if [[ "${PUSH:-0}" == "1" && ( -z "${IMAGE_NAMESPACE:-}" || "${ALLOW_DIRTY:-0}" == "1" ) ]]; then
  echo "ERROR: PUSH=1 needs IMAGE_NAMESPACE and a clean working tree" >&2
  exit 1
fi

GIT_COMMIT="$(git rev-parse HEAD)"
TAG="${GIT_COMMIT:0:12}"
BUILD_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
PREFIX="${IMAGE_NAMESPACE:+${IMAGE_NAMESPACE}/}"
BACKEND="${PREFIX}ipl-backend"
FRONTEND="${PREFIX}ipl-frontend"

tags() { local image="$1"; echo "-t ${image}:${TAG}"; [[ "${TAG_LATEST:-0}" == "1" ]] && echo "-t ${image}:latest"; return 0; }

echo "commit ${GIT_COMMIT} -> tag ${TAG}; build time ${BUILD_TIME}"
# shellcheck disable=SC2046
docker build -f backend/Dockerfile --target runtime \
  --build-arg GIT_COMMIT="${GIT_COMMIT}" --build-arg BUILD_TIME="${BUILD_TIME}" $(tags "${BACKEND}") .
# shellcheck disable=SC2046
docker build --target runtime \
  --build-arg GIT_COMMIT="${GIT_COMMIT}" --build-arg BUILD_TIME="${BUILD_TIME}" $(tags "${FRONTEND}") frontend

if [[ "${PUSH:-0}" == "1" ]]; then
  for image in "${BACKEND}" "${FRONTEND}"; do
    docker push "${image}:${TAG}"
    [[ "${TAG_LATEST:-0}" == "1" ]] && docker push "${image}:latest"
  done
fi

echo "built ${BACKEND}:${TAG} and ${FRONTEND}:${TAG}$([[ "${TAG_LATEST:-0}" == "1" ]] && echo " (+ :latest)")"
echo "run them with: IMAGE_TAG=${TAG} BACKEND_IMAGE=${BACKEND} FRONTEND_IMAGE=${FRONTEND} docker compose up -d"
