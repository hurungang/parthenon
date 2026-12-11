# Multi-stage frontend image.
#
# The last stage is `dev`, so `docker build` (and docker-compose) keeps the
# current Vite dev-server behaviour. Production builds must use
# `--target prod`, which serves the compiled SPA from nginx on port 80.

FROM node:20-alpine AS deps

WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund

FROM deps AS build

COPY . .

# VITE_* values are compiled into the bundle. They are build inputs, not
# runtime configuration; changing one requires a new image.
ARG VITE_API_BASE_URL=/api/v1
ARG VITE_WS_BASE_URL=/ws
ARG VITE_OIDC_AUTHORITY=
ARG VITE_OIDC_CLIENT_ID=
ARG VITE_OTEL_COLLECTOR_URL=
ARG VITE_OTEL_SERVICE_NAME=parthenon-frontend
ARG VITE_MCP_ENDPOINT=

ENV VITE_API_BASE_URL=${VITE_API_BASE_URL} \
    VITE_WS_BASE_URL=${VITE_WS_BASE_URL} \
    VITE_OIDC_AUTHORITY=${VITE_OIDC_AUTHORITY} \
    VITE_OIDC_CLIENT_ID=${VITE_OIDC_CLIENT_ID} \
    VITE_OTEL_COLLECTOR_URL=${VITE_OTEL_COLLECTOR_URL} \
    VITE_OTEL_SERVICE_NAME=${VITE_OTEL_SERVICE_NAME} \
    VITE_MCP_ENDPOINT=${VITE_MCP_ENDPOINT}

RUN npm run build

FROM nginx:1.25-alpine AS prod

COPY nginx.prod.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q -O /dev/null http://localhost/health || exit 1

FROM deps AS dev

COPY . .

EXPOSE 5173
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
