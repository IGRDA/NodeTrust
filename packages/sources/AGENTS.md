# sources

The Source port and its adapters. Turns a fetch request plus a WorldClock into a preserved DocumentVersion.

## Owns
- The Source port (a `typing.Protocol`) and its conformance suite: time-gating, budget, error
  taxonomy, determinism, absence of forbidden capabilities
- Adapters: synthetic, gleif, web-search, web-fetch, wayback, ofac, eu-consolidated, uk-ofsi, edgar, companies-house
- **MCP wrapping**: where an MCP server is the best implementation (Playwright MCP, Crawl4AI,
  Tavily), it is wrapped here. An MCP tool knows nothing about as_of, so the wrapper
  post-filters on published_at and REFUSES UNDATED RESULTS in replay mode (INV-093)
- The **tool registry** and its denylist (INV-091, INV-092)
- robots.txt and rate-limit enforcement (in the port, not by policy)
- Content-addressed blob storage of retrieved bytes

This port exists for **uniformity, not comparison** — we never compare GLEIF against EDGAR.
Judge it by whether adapters stay thin.

## Does not own
- Extracting facts. Adapters return documents.
- Ever registering an OpenSanctions adapter. It is reference-only — see ADR-0021.
- Ever registering an MCP server that exposes OpenSanctions or a pre-linked sanctions/ownership
  graph (Financial Crime Screening MCP, Sanctions Evasion Network MCP, CompanyLens, Sift, and
  anything like them) — ADR-0042. They are the aggregator with a nicer interface.
- Letting a research adapter call MCP directly. Runtime MCP lives behind this port or nowhere.
