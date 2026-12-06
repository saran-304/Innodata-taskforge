# DEVFACTORY web application (FastAPI backend, DEVFACTORY app, legacy factory dashboard).
#
#   docker build -t devfactory-web .
#   docker compose up -d --build      # web + background worker (see docker-compose.yml)
#
# Database migrations run on start (TASKFORGE_AUTO_MIGRATE=1, additive Alembic migrations).
# Runtime data (SQLite database, bare repository clones) lives in TASKFORGE_DATA_DIR=/data.
#
# The image contains the Docker CLI (client only, no daemon). It can start test
# sandboxes only when a Docker daemon is reachable, which the default Compose
# stack does NOT provide: generated-task validation needs the opt-in
# docker-compose.sandbox.yml (see INSTALLATION_GUIDE.md and SECURITY.md).
# Harbor is not included; the legacy Harbor actions run on a validation host.
FROM docker:28-cli@sha256:625d9431a9f54c5a2bc90f24f0e1c3d55b1349fd857dd85035f98c2c9acbdd4d AS dockercli

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TASKFORGE_ENV=production \
    TASKFORGE_DATA_DIR=/data \
    PORT=8000

# git is needed for bare clones of imported repositories (repository code is never executed here:
# tests of imported code run only inside sandbox containers started through the Docker CLI).
RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker

WORKDIR /srv/taskforge/click-task-factory
COPY click-task-factory/requirements-web.txt ./
# Behind a TLS-intercepting proxy, pass its CA as a build secret (never stored
# in a layer):  docker build --secret id=pip_ca,src=/path/to/ca.crt ...
RUN --mount=type=secret,id=pip_ca,required=false \
    if [ -s /run/secrets/pip_ca ]; then export PIP_CERT=/run/secrets/pip_ca; fi; \
    pip install --no-cache-dir -r requirements-web.txt

# Application code, task sources, packages and the recorded evidence that the
# dashboard displays. Secrets are never copied (.dockerignore).
COPY *.md /srv/taskforge/
COPY click-task-factory/ /srv/taskforge/click-task-factory/

RUN useradd --create-home --uid 10001 taskforge \
 && mkdir -p /data \
 && chown -R taskforge /data /srv/taskforge/click-task-factory/output /srv/taskforge/click-task-factory/validation
USER taskforge

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+__import__('os').environ.get('PORT','8000')+'/api/health',timeout=4).status==200 else 1)"
WORKDIR /srv/taskforge/click-task-factory/backend
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*' --no-server-header"]
