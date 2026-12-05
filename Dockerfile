# TaskForge AI web application (FastAPI backend + static dashboard).
#
#   docker build -t taskforge-web .
#   docker run -p 127.0.0.1:8000:8000 -e TASKFORGE_API_TOKEN=... taskforge-web
#
# This image serves the dashboard, the API and the recorded pipeline/Harbor
# evidence. It does not contain Docker or Harbor, so the build and validate
# actions report a clear error here; run those on a validation worker host
# (see DEPLOYMENT.md).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TASKFORGE_ENV=production \
    PORT=8000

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
 && chown -R taskforge /srv/taskforge/click-task-factory/output /srv/taskforge/click-task-factory/validation
USER taskforge

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+__import__('os').environ.get('PORT','8000')+'/api/health',timeout=4).status==200 else 1)"
WORKDIR /srv/taskforge/click-task-factory/backend
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*' --no-server-header"]
