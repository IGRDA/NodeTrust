FROM python:3.12.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd --gid 10003 nodetrust \
    && useradd --uid 10003 --gid nodetrust --no-create-home --shell /usr/sbin/nologin nodetrust \
    && mkdir -p /opt/nodetrust/bin \
    && chown -R nodetrust:nodetrust /opt/nodetrust

COPY --chown=nodetrust:nodetrust infra/containers/model-egress-proxy/restricted_proxy.py /opt/nodetrust/bin/restricted_proxy.py
COPY --chown=nodetrust:nodetrust infra/containers/model-egress-proxy/proxy_healthcheck.py /opt/nodetrust/bin/proxy_healthcheck.py

USER 10003:10003
ENTRYPOINT ["python", "/opt/nodetrust/bin/restricted_proxy.py"]
