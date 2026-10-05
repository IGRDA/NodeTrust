FROM ghcr.io/astral-sh/uv:0.11.7 AS uv-bin

FROM python:3.12.13-slim-bookworm AS build-base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/nodetrust/venv \
    UV_PYTHON_DOWNLOADS=never

COPY --from=uv-bin /uv /uvx /usr/local/bin/

WORKDIR /opt/nodetrust/workspace
COPY pyproject.toml uv.lock ./
COPY apps/api apps/api
COPY apps/cli apps/cli
COPY apps/mcp-server apps/mcp-server
COPY apps/worker apps/worker
COPY packages packages

FROM build-base AS api-build
RUN uv sync \
    --frozen \
    --no-dev \
    --no-editable \
    --package nodetrust-api

FROM build-base AS worker-build
RUN uv sync \
    --frozen \
    --no-dev \
    --no-editable \
    --package nodetrust-worker

FROM build-base AS replay-build
RUN uv sync \
    --frozen \
    --no-dev \
    --no-editable \
    --package nodetrust-simulation

FROM python:3.12.13-slim-bookworm AS runtime-base

ENV PATH=/opt/nodetrust/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VIRTUAL_ENV=/opt/nodetrust/venv

RUN groupadd --gid 10001 nodetrust \
    && useradd \
        --uid 10001 \
        --gid nodetrust \
        --no-create-home \
        --shell /usr/sbin/nologin \
        nodetrust \
    && mkdir -p \
        /opt/nodetrust/bin \
        /var/lib/nodetrust/mailboxes/evidence-pack \
        /var/lib/nodetrust/mailboxes/research-task \
        /var/lib/nodetrust/mailboxes/signed-claimset \
        /var/lib/nodetrust/mailboxes/unsigned-claimset \
        /var/lib/nodetrust/operational/claimset-signer \
        /var/lib/nodetrust/operational/committer \
        /var/lib/nodetrust/operational/planner \
        /var/lib/nodetrust/operational/projector \
        /var/lib/nodetrust/operational/research-worker \
        /var/lib/nodetrust/retained-blobs \
    && chown -R nodetrust:nodetrust /opt/nodetrust /var/lib/nodetrust

COPY --chmod=0555 --chown=nodetrust:nodetrust \
    infra/containers/python-service/runtime-entrypoint.sh \
    /opt/nodetrust/bin/runtime-entrypoint.sh
COPY --chown=nodetrust:nodetrust \
    infra/containers/python-service/healthcheck.py \
    /opt/nodetrust/bin/healthcheck.py
COPY --chown=nodetrust:nodetrust \
    infra/containers/python-service/worker_healthcheck.py \
    /opt/nodetrust/bin/worker-healthcheck.py

USER 10001:10001
ENTRYPOINT ["/opt/nodetrust/bin/runtime-entrypoint.sh"]

FROM runtime-base AS api-runtime
COPY --from=api-build --chown=nodetrust:nodetrust \
    /opt/nodetrust/venv \
    /opt/nodetrust/venv
COPY --from=build-base --chown=nodetrust:nodetrust \
    /opt/nodetrust/workspace/apps/cli/src \
    /opt/nodetrust/cli-src
# The mailbox drain composes the research pipeline, so this image also carries the worker
# source. The API process itself never imports it — it only publishes a request.
COPY --from=build-base --chown=nodetrust:nodetrust \
    /opt/nodetrust/workspace/apps/worker/src \
    /opt/nodetrust/worker-src
EXPOSE 8000
CMD ["nodetrust-api"]

FROM runtime-base AS worker-runtime
COPY --from=worker-build --chown=nodetrust:nodetrust \
    /opt/nodetrust/venv \
    /opt/nodetrust/venv
CMD ["nodetrust-planner"]

FROM runtime-base AS replay-runtime
COPY --from=replay-build --chown=nodetrust:nodetrust \
    /opt/nodetrust/venv \
    /opt/nodetrust/venv
CMD ["nodetrust-replay-runtime"]
