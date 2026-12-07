# syntax=docker/dockerfile:1
#
# Frontend image for the IPL Live Win Predictor: the React/Vite build served by Nginx, which also
# forwards /api, /health and /version to the backend so the app and the API share one origin.
# Build context: frontend/, e.g.
#   docker build --target runtime -t ipl-frontend:local frontend
#
# Targets:
#   test     unit/component tests and the strict type check (the build fails if either fails)
#   runtime  Nginx (unprivileged, port 8080) serving dist/

ARG NODE_IMAGE=node:22.23.5-bookworm-slim
ARG NGINX_IMAGE=nginxinc/nginx-unprivileged:1.28.2-alpine

FROM ${NODE_IMAGE} AS build
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .

FROM build AS test
RUN npm test && npm run typecheck

FROM build AS dist
RUN npm run build

FROM ${NGINX_IMAGE} AS runtime

ARG GIT_COMMIT=""
ARG BUILD_TIME=""
LABEL org.opencontainers.image.title="ipl-frontend" \
      org.opencontainers.image.description="IPL Live Win Predictor web app (Nginx + React build)" \
      org.opencontainers.image.source="https://github.com/sidGoswami725/SPE-Final-Project" \
      org.opencontainers.image.revision="${GIT_COMMIT}" \
      org.opencontainers.image.created="${BUILD_TIME}"

# host:port of the backend service. Compose: backend:8000. Kubernetes: the backend Service name.
ENV BACKEND_UPSTREAM=backend:8000

# The image's entrypoint renders templates into /etc/nginx/conf.d/ with envsubst at start-up.
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=dist /src/dist /usr/share/nginx/html

# Runs as the image's unprivileged nginx user (uid 101).
EXPOSE 8080
