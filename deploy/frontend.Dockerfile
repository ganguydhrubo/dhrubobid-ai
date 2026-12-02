# syntax=docker/dockerfile:1.7
FROM node:22-alpine AS build
WORKDIR /source
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm ci
COPY frontend/ ./
ENV VITE_API_BASE=/api/v1
RUN npm run build

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
COPY deploy/Caddyfile /etc/caddy/Caddyfile
RUN SITE_ADDRESS=validator.invalid caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
COPY --from=build /source/dist/ /srv/
COPY LICENSE /srv/LICENSE.txt
COPY NOTICE /srv/NOTICE.txt
