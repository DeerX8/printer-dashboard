# Build the static frontend, then serve it (and reverse-proxy the API/WS/camera)
# with Caddy. Build context is the repo root (see docker-compose.yml).
FROM node:20-alpine AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM caddy:2-alpine
COPY --from=build /app/dist /srv
COPY Caddyfile /etc/caddy/Caddyfile
