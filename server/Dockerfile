FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
# Phase 5: ffprobe validates music uploads, ffmpeg composes montages (worker).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
# Optional extra CA bundle for builds behind a TLS-intercepting proxy:
#   docker build --secret id=extra_ca,src=/path/to/ca.pem ./server
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -f /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca; fi; \
    pip install -r requirements.txt

COPY alembic.ini ./
COPY csdemo ./csdemo
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# Runs as this unprivileged user. Bind-mounted data dirs must be writable by
# uid 10001: the one-shot `volumes-init` compose service (user: root) fixes that
# before api/worker/bot start (see docker-entrypoint.sh).
RUN useradd --system --uid 10001 csdemo && mkdir -p /data && chown csdemo /data
USER csdemo

ENV CSDEMO_DATA_DIR=/data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health').status==200 else 1)"
# The same image runs the API (default CMD), the parse worker (arq csdemo.worker.WorkerSettings)
# and the Telegram bot (python -m csdemo.bot); see docker-compose.yml.
ENTRYPOINT ["docker-entrypoint.sh"]
# Forwarded headers (X-Forwarded-Proto/For) are trusted only from the IPs in
# FORWARDED_ALLOW_IPS (uvicorn reads it; compose sets it to the web container's
# fixed address, i.e. nginx, which itself trusts them only from cloudflared).
ENV FORWARDED_ALLOW_IPS=127.0.0.1
CMD ["uvicorn", "csdemo.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
