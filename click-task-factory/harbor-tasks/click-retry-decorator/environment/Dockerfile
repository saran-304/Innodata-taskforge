# TaskForge AI environment: pallets/click @ cf19179e8e2fd54c601378cec9e0d21bb12b6fb1
# Self-contained: the baseline source (git archive of the commit) and pinned test
# dependencies (wheels) are part of the build context, so no network is needed
# beyond pulling the pinned base image.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PIP_NO_INDEX=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY wheels/ /opt/taskforge/wheels/
COPY click-baseline.tar.gz BASELINE.json /opt/taskforge/

RUN mkdir -p /app \
    && tar -xzf /opt/taskforge/click-baseline.tar.gz -C /app \
    && python -m pip install --no-index --find-links /opt/taskforge/wheels \
        pytest==8.4.1 pytest-json-ctrf==0.3.5 flit_core==3.12.0 \
    && python -m pip install --no-index --no-build-isolation --no-deps -e /app \
    && rm /opt/taskforge/click-baseline.tar.gz

WORKDIR /app
