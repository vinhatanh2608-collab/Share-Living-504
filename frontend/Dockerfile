FROM node:22.23.5-bookworm-slim AS build

WORKDIR /app
RUN chown node:node /app
USER node
COPY --chown=node:node frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY --chown=node:node frontend/index.html frontend/tsconfig.json frontend/vite.config.ts frontend/build-security.mjs frontend/build-security.d.mts frontend/postcss.config.js frontend/tailwind.config.js ./
COPY --chown=node:node frontend/src ./src
COPY --chown=node:node frontend/public ./public
ARG APP_DOMAIN
ARG PUBLIC_STORAGE_ENDPOINT
RUN VITE_API_URL="https://${APP_DOMAIN}/api/v1" VITE_WS_URL="wss://${APP_DOMAIN}/ws" \
    VITE_STORAGE_URL="${PUBLIC_STORAGE_ENDPOINT}" SHARED_LIVING_RELEASE=1 npm run build

FROM caddy:2.11.9-alpine
RUN mkdir -p /data/caddy /config/caddy /etc/caddy/sites && chown -R 10001:10001 /data /config
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
USER 10001:10001
