# models

The Model port, the model registry and per-role assignment.

## Owns
**Policy, not transport.** LiteLLM is adopted for provider auth, retries, streaming, token
counting and response-schema coercion. What this package owns:
- Role -> model config, changeable without touching code
- **Judge independence: the judge's PROVIDER must differ from the extractor's provider** for
  the same claim (hard failure, INV-030)
- Cost, token and latency accounting keyed by config_hash into the experiment registry
- The cli-harness adapter: Codex, Claude Code, OpenCode

## Does not own
- Choosing a model implicitly. Every assignment is configuration and is logged.
- Silently falling back to another provider on failure.
