# CON-002 — Local first; cloud requires explicit approval

**Status:** Binding · **Enforced at:** Process + review

## Rule
Everything runs on this machine. No data leaves it without explicit, per-case approval.

## Consequences already taken
- Langfuse is **self-hosted** rather than LangSmith, despite a LangSmith key being available —
  hosted tracing would send every prompt, document and extracted fact off the machine.
- Postgres and Neo4j run in local containers.
- Crawl4AI/Playwright self-hosted rather than a managed scraping service.

## Unavoidable egress, and its bounds
Model APIs (OpenAI, Mistral, Gemini, Groq, DeepSeek) and search (Tavily) necessarily receive
prompts and queries. Bounds: no sealed-repo content, no gold labels, and no credentials are
ever sent. Prompts contain public-source text and the specific research question.

## When cloud is considered
Only for scale, and only with approval: replay corpus exceeding local disk, graph exceeding
memory, or parallel experiments exceeding one machine. See [OPS-005](../40-operations/OPS-005-local-setup.md).
