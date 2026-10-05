# CON-001 — Public sources only

**Status:** Binding · **Enforced at:** Source port (code) + review

## Rule
Only publicly accessible sources. Never authenticated content, never paywalled content,
never anything behind a login, never anything obtained by circumventing an access control.

## Enforcement
- The Source port carries no credential-passing capability for content sites. An adapter that
  needs a login cannot be expressed.
- `robots.txt` is respected by the fetcher. A disallowed path is a **hard failure**, not a
  warning that gets ignored in a loop.
- Rate limits and backoff are enforced in the port, not left to each adapter.
- A declared User-Agent identifies the client.

## Why it is architectural, not just legal
The evidence contract requires that a user be able to open the cited source and see the
quoted span. Evidence behind a paywall is not verifiable, so it fails the contract on its own
terms — the legal position and the design position agree.

## Registry API keys
Free, registered API access (Companies House, EDGAR) is public access under terms, and is
permitted. Registering for a key is not circumvention.
