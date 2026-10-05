FROM node:24.20.0-bookworm-slim AS web-build

ENV COREPACK_HOME=/opt/corepack \
    PNPM_HOME=/opt/pnpm
ENV PATH=${PNPM_HOME}:${PATH}

WORKDIR /opt/nodetrust/workspace

COPY package.json pnpm-lock.yaml ./
COPY infra/containers/web/pnpm-workspace.container.yaml pnpm-workspace.yaml
COPY apps/web/package.json apps/web/package.json
COPY apps/web/index.html apps/web/tsconfig.json apps/web/
COPY apps/web/vite.config.ts apps/web/gateway-rules.mjs apps/web/
COPY apps/web/public apps/web/public
COPY apps/web/src apps/web/src
COPY packages/contracts-codegen/generated/typescript packages/contracts-codegen/generated/typescript
RUN corepack enable \
    && corepack prepare pnpm@11.25.0 --activate \
    && pnpm --version | grep -Fx '11.25.0' \
    && pnpm install --frozen-lockfile \
    && pnpm --filter @nodetrust/web build \
    && rm -rf /opt/corepack /opt/pnpm node_modules apps/web/node_modules

FROM node:24.20.0-bookworm-slim AS web-runtime

ENV NODE_ENV=production

RUN groupadd --gid 10002 nodetrust \
    && useradd \
        --uid 10002 \
        --gid nodetrust \
        --no-create-home \
        --shell /usr/sbin/nologin \
        nodetrust \
    && mkdir -p /opt/nodetrust/web/dist \
    && chown -R nodetrust:nodetrust /opt/nodetrust

COPY --from=web-build --chown=nodetrust:nodetrust \
    /opt/nodetrust/workspace/apps/web/dist \
    /opt/nodetrust/web/dist
COPY --chown=nodetrust:nodetrust \
    infra/containers/web/health-server.mjs \
    /opt/nodetrust/web/server.mjs
COPY --chown=nodetrust:nodetrust \
    apps/web/gateway-rules.mjs \
    /opt/nodetrust/web/gateway-rules.mjs

USER 10002:10002
EXPOSE 5173
ENTRYPOINT ["node", "/opt/nodetrust/web/server.mjs"]
