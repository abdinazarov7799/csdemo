# Build stage
FROM node:22.11.0-alpine3.20 AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# Runtime stage: static files + /api reverse proxy, as an unprivileged user
# (uid 101; listens on 8080 = local, 8081 = Cloudflare Tunnel; see nginx.conf).
FROM nginxinc/nginx-unprivileged:1.30.6-alpine3.24
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY csdemo-locations.conf /etc/nginx/csdemo-locations.conf
COPY --from=build /app/dist /usr/share/nginx/html
USER 101
EXPOSE 8080 8081
