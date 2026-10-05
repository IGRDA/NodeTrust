# OPS-005 — Local setup

The maintained installation procedure is [Local setup in the README](../../README.md#local-setup).
It covers prerequisites, generated credentials, migrations, Docker readiness, port overrides,
frontend development, and a private cloud VM accessed through SSH.

Use Python 3.12.13, Node 24.20.0 and pnpm 11.25.0, as pinned in the manifests. Install dependencies
with `uv sync --frozen --all-packages` and `pnpm install --frozen-lockfile`. The pnpm build policy
permits the esbuild installation script only; do not enable arbitrary dependency build scripts.

On macOS with Colima, keep the checkout under a host directory shared with the VM. A temporary
macOS directory under `/private/var/folders` may not be shared. A missing bind-mounted configuration
must fail startup; it must not be silently created as an empty directory. Ensure the Docker VM has
space for the images, build cache and PostgreSQL growth. Host free space alone does not establish
that the Docker VM has room. Inspect `docker system df` when troubleshooting; do not prune data volumes.

The quick start brings up exactly PostgreSQL, API and web. It does not install model CLIs, run
research, provide signing keys, seed company data, or provision a graph console user. Follow
[Local runtime](../local-runtime.md) to configure those capabilities explicitly.

For the full isolated topology, configure every required secret path, frozen run configuration,
model binding and network capability before using `compose.yaml` or `compose.local-live.yaml`.
`docker compose config --quiet` validates interpolation without printing secret values; avoid
sharing the output of a plain `docker compose config` with real environment values.

Keep provider credentials in a secret manager or private environment files. No other repository's
credentials are required by the basic setup. Availability of a developer's subscription CLI does
not imply that another installation has that CLI or subscription. Model bindings must point to
locally installed, explicitly selected executables; never silently switch providers.

The sealed evaluation repository is not needed for installation. Do not create or copy it during
setup, and never inspect it from a working agent. Aggregate evaluation is available only through
`nodetrust eval score`; see [evaluation boundaries](../evaluation.md).

See [Security](../../SECURITY.md) before publishing code or changing network exposure.
