# TaskForge AI environment: pallets/click @ {commit}
# Self-contained: the baseline source (git archive of the commit) and pinned test
# dependencies (wheels) are part of the build context, so no network is needed
# beyond pulling the pinned base image.
FROM {base_image}

ENV PIP_NO_INDEX=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY wheels/ /opt/taskforge/wheels/
COPY click-baseline.tar.gz BASELINE.json /opt/taskforge/

RUN mkdir -p /app \
    && tar -xzf /opt/taskforge/click-baseline.tar.gz -C /app \
    && python -m pip install --no-index --find-links /opt/taskforge/wheels \
        {pinned_requirements} \
    && python -m pip install --no-index --no-build-isolation --no-deps -e /app \
    && rm /opt/taskforge/click-baseline.tar.gz

WORKDIR /app
