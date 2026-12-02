FROM node:22.23.5-alpine3.24

WORKDIR /app
ENV NODE_ENV=production
COPY package.json package-lock.json ./
# Optional extra CA bundle for builds behind a TLS-intercepting proxy:
#   docker build --secret id=extra_ca,src=/path/to/ca.pem ./steam-gc
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/extra_ca; fi; \
    npm ci --omit=dev --no-audit --no-fund
COPY src ./src

# Refresh token of the bot account lives here (mount a volume).
RUN mkdir -p /state && chown node:node /state
VOLUME ["/state"]
USER node
ENV STATE_DIR=/state PORT=8090
EXPOSE 8090
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD wget -qO- http://127.0.0.1:8090/health >/dev/null || exit 1
CMD ["node", "src/server.js"]
