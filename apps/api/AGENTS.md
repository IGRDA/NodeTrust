# apps/api

FastAPI. Exposes the five verbs of [DOM-007](../../docs/10-domain/DOM-007-query-surface.md)
— `PROFILE`, `PATH`, `SCREEN`, `DELTA`, `ASK` — plus run introspection and read-only ambiguity
explanation.

The runtime exposes `PROFILE`, `PATH`, `SCREEN`, `DELTA`, `ASK`, fact/citation explanation, and
run submission/status through narrow accepted-knowledge ports. Operator controls authorize frozen, independently adjudicated database batches through the isolated
Committer command channel; they cannot change judge decisions. `reject`, `abstain`, and `follow_up` records may be shown
so uncertainty remains auditable, but the API cannot resolve them.

**Thin by rule.** It wires packages and serialises responses. Any domain logic here is a
layering error; push it down to `packages/domain` or the owning package.

Request/response types are generated from `contracts/schema/`. The same schemas generate the
front end's types, which is what keeps the two in agreement.

FastAPI owns unversioned routes such as `/profiles`, `/deltas`, and `/facts`. The deployed web
gateway owns `/api/v1`, strips that prefix exactly, and forwards to these routes; do not duplicate
versioned handlers in this package. Retained document bytes are reachable only through the exact
fact/version/evidence provenance route and its public read ports, never by a generic document path.
