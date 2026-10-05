# Security and public releases

NodeTrust is a private analyst workbench, not an authenticated public SaaS application.
Bind local services to loopback. Use an SSH tunnel for a personal cloud VM, or provide an
authenticated HTTPS gateway and a reviewed deployment before sharing access.

## Before making a repository public

Scan the exact commit and every branch and tag that will be published. Keep local research
reports, recordings, exports, credentials and agent state out of the published tree. Review
third-party material and personal information separately from automated secret detection.

If a credential was ever committed, revoke or rotate it before publication. Replacing Git
history does not revoke credentials or erase existing clones and GitHub cached commit views.
Follow [GitHub's sensitive-data removal procedure](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository).
After a history replacement, collaborators should clone again rather than merge old branches.
Keep any private recovery bundle outside published refs and never upload the original checkout
as a ZIP, including its local files or `.git` directory.

Check repository visibility, branches, tags, pull requests, releases, Actions logs/artifacts,
Pages, wikis and discussions before publication. Prefer a new repository containing only a
reviewed snapshot when old non-sensitive history must also be inaccessible.

## Scan before pushing

Install [Gitleaks 8.30.1](https://github.com/gitleaks/gitleaks/releases/tag/v8.30.1) and verify the
release checksum. From the repository root:

```sh
python3 scripts/scan-secrets.py
```

The script scans tracked and untracked non-ignored working files, then all reachable Git history.
It redacts findings and does not read ignored local credentials. It rejects publishable symlinks
instead of following them outside the checkout. Review staged changes separately before committing;
the working-file scan examines the current file contents, not an older staged version.

`.gitleaks.toml` retains upstream detection and allows only exact deterministic public test keys,
explicit fake test tokens, and non-secret code identifiers. Never use those fixture keys in a
runtime. Do not add broad path/commit exceptions or allowlist a leaked production credential.
The `Secrets` GitHub workflow runs both scans with a checksum-pinned scanner and read-only access.
Any finding in the published history blocks the check.

Also review filenames, private customer data, source documents, traces, screenshots, exports,
internal URLs and licensing. Pattern scanning cannot prove the absence of every secret or identify
all confidential business data. Do not upload raw audit output or local diagnostic bundles.

## Local and deployment controls

- `.dev-secrets/`, `.env*` (except templates), retained blobs, databases, traces, browser output,
  private key files, and local agent state are excluded from Git and Docker build contexts.
- Generated local passwords have file mode `0600`; their directory has mode `0700`.
  Keep them out of shell history, issue reports, screenshots, logs and image build arguments.
- Store deployment secrets outside the checkout or in a secret manager; grant each process only
  its own credentials. Docker access itself is privileged access to the application's environment.
- Researcher and Extractor have no database credentials. Planner access is read-only and RLS-scoped.
  Only the committer accepts facts; its model egress is allowlisted. The judge provider must differ
  from the extractor provider. Do not restore the removed bootstrap-credential research profile.
- Keep PostgreSQL and Neo4j private. Back up authoritative PostgreSQL, retained evidence and
  private configuration, and verify restore procedures. Neo4j alone is not a backup.
- The small development Compose stack does not implement production worker isolation or
  multi-user access controls. See [local runtime](docs/local-runtime.md) and
  [operations](docs/40-operations/) for the additional capabilities.

For an older installation, inspect `docker compose ... ps --all` privately: removing a service
from a Compose file does not stop its existing container. Stop obsolete `mvp-register-producer`
and `mvp-register-committer` containers before enabling the isolated replacement. Do not pass
`--volumes` or prune database volumes as part of that cleanup.

## Dependency checks

```sh
pnpm audit
uv export --frozen --all-packages --no-emit-workspace --format requirements-txt \
  --no-hashes --no-header --output-file /tmp/nodetrust-audit-requirements.txt
uvx pip-audit -r /tmp/nodetrust-audit-requirements.txt --no-deps --disable-pip
```

Check container operating-system packages separately as part of deployment maintenance. The
application dependency checks do not scan image layers or external model/CLI installations.
Do not post secrets in public issues. If you discover an exposure, redact the report and use the
repository's private vulnerability-reporting channel when available.
