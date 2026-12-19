# syntax=docker/dockerfile:1
FROM node:22-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund && npm cache clean --force
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
# Start HTTPS only when the two certificate files are there.
COPY --chmod=755 <<'SCRIPT' /docker-entrypoint.d/50-tls.sh
#!/bin/sh
set -eu
mkdir -p /etc/nginx/tls.d
rm -f /etc/nginx/tls.d/tls.conf
certs=/etc/nginx/certs
if [ -f "$certs/fullchain.pem" ] && [ -f "$certs/privkey.pem" ]; then
  cat >/etc/nginx/tls.d/tls.conf <<CONF
listen 443 ssl;
ssl_certificate $certs/fullchain.pem;
ssl_certificate_key $certs/privkey.pem;
CONF
fi
SCRIPT
EXPOSE 80 443
