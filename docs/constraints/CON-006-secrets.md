# CON-006 — Secrets

**Status:** Binding · **Enforced at:** Process + trace redaction

## Rule
API keys are read from the environment at process start. Never committed, never written to
the database, never logged, redacted from traces.

Key **names** may appear in traces and configs. Key **values** never do.

## Practices
- Use a private environment file outside the checkout or a deployment secret manager.
  Local development passwords are generated under the ignored `.dev-secrets/` directory.
- Trace exporters run a redaction pass before export.
- The producer runs without database credentials — there is nothing to leak, because nothing
  is provisioned.
- A secret in a commit is a revoke-and-rotate incident, not a `git rm`.
