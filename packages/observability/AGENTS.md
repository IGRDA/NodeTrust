# observability

OpenTelemetry instrumentation and the TraceQuery surface that lets a role read its own traces.

## Owns
- OTel GenAI-convention spans with run_id, sim_date, role, model, cost, config_hash
- Per-role trace streams
- TraceQuery: read-only, role-scoped, sealed-repo-redacted
- Langfuse exporter (default), swappable

## Does not own
- Letting trace content become a fact. Traces are operational memory.
- Exposing another role's traces by default.
