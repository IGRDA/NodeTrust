# apps/mcp-server

NodeTrust's own MCP server — role 3 of [ARC-009](../../docs/architecture.md).

Exposes the read surface as declared MCP tools, so a Codex / Claude Code / OpenCode session,
or the Planner, can query the graph through a typed, scoped, logged interface instead of raw
SQL.

| Tool | Returns |
|---|---|
| `profile(entity, as_of)` | Evidence-backed dossier + exposure + coverage |
| `path(a, b, as_of)` | Ranked paths with per-hop evidence |
| `delta(from, to, scope)` | Changes with `cause` |
| `check_identifier(namespace, value)` | Existing entity or null |
| `open_questions(entity)` | Unresolved cases and gaps |
| `watch_targets(entity)` | Sources tracked, with yield scores |
| `explain_fact(fact_id)` | Evidence, decisions, versions |

**Read-only. There is no `commit` tool and there will not be one** — writes go through the
Committer's `SECURITY DEFINER` functions or they do not happen.

Every call is RLS-scoped to the caller's assigned entities and recorded in the trace with its
`config_hash`.
