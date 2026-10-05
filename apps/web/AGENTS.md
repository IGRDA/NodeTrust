# apps/web

Vite + React + TypeScript + Cytoscape.js. See [ARC-007](../../docs/architecture.md).

The workspace exposes connections, exposure, properties, citations, history, and a bitemporal
`as_of` scrubber, exposure rendered as an interval band, and coverage as a first-class panel.

The shell and single light palette live in `src/shell/` and `src/design.css`; style
with the tokens (`var(--ink)`, `var(--accent)`, …) rather than literal colours.
Legacy pages (`.shell`) use the same palette.

Types are **generated** from `contracts/schema/`. Never hand-edit them.
E2E: Playwright with `video: on`, driving the `@ui`-tagged scenarios in `contracts/features/`.

Browser requests use the deployed `/api/v1/...` convention. The web gateway removes exactly that
prefix before forwarding to the API's unversioned contract; client code must not call container
hostnames directly or invent a second versioned API surface.
