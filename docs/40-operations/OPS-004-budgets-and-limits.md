# OPS-004 — Budgets and limits

**Status:** Accepted

## Budget is a first-class input, not a safety net

Every `ResearchTask` carries a budget. Every day carries a budget. Exhaustion is a **normal,
recorded outcome** that appears in the coverage report — never a silent truncation, never a
crash.

```
budget
  max_tokens_in / max_tokens_out
  max_cost_usd
  max_tool_calls
  max_wall_seconds
  max_fetches_per_source
```

## Layers

| Layer | Bound | On breach |
|---|---|---|
| Task | tokens, calls, wall time | Task ends, partial `EvidencePack` returned with `budget_exhausted`, open questions recorded |
| Entity-day | cost across all tasks for one entity | Remaining tasks deferred to tomorrow, recorded in coverage |
| Run-day | total cost for the simulated day | Lower-priority entities deferred; the day still completes |
| Source | requests/second, requests/day per adapter | Semaphore blocks; never a retry storm |

## Rate limits and politeness

Enforced **in the Source port**, not in each adapter and not by convention:

- `robots.txt` respected; violations are a hard failure, not a warning ([CON-001](../constraints/CON-001-public-sources-only.md)).
- Per-domain rate limits with backoff and jitter.
- A declared User-Agent identifying the client.
- Conditional requests (`If-None-Match`, `If-Modified-Since`) — cheaper and politer, and
  a `304` is meaningful evidence that nothing changed.

## Cost accounting

Every model call records tokens, cost, latency, role, adapter and `config_hash`. This makes
**verified facts per dollar** computable per configuration — the number needed to argue this
beats analyst economics, and the number that exposes an architecture winning by brute force.

## Local ceilings while iterating

Defaults for development, overridable per scenario:

| Bound | Default |
|---|---|
| Cost per simulated day | 2 USD |
| Cost per 30-day replay | 60 USD |
| Tool calls per research task | 40 |
| Wall clock per research task | 300 s |

Replay after the first capture is near-free — the corpus is on disk. The costs above are
model inference, not fetching.
