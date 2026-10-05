# Entity intelligence and country policy

The workspace reads accepted knowledge only. The production demo corpus and switch have been removed; synthetic research sources are rejected when the WorldClock is live. The synthetic dataset download and API endpoint are also removed; synthetic generation remains isolated in evaluation tooling and test fixtures. Schema-2 live investigations still open, keeping IDs, clocks, filters and citation references. Legacy synthetic bookmarks never resolve against the live API. New saves use schema 3 and pin the country-policy revision.

Apply pending migrations with `uv run nodetrust db migrate` before starting the updated API. Migration `0042_intelligence` adds the policy revision table, a configuration-only update function, and relationship vocabulary. It does not populate research data or delete existing records. The API role still cannot write accepted facts. PostgreSQL is authoritative and existing fact qualifiers continue through the outbox to graph projection.

## Country policy

The initial user policy rates CN yellow (elevated), RU and CU red (high). All other countries are unrated. These are user preferences, not official sanctions classifications. The workspace editor records new revisions and rejects stale updates. Saved revisions remain readable for investigation and export reproducibility.

`GET /country-risk-policy?revision=…` reads a revision (latest if omitted); `PUT /country-risk-policy` supplies the current revision and complete ratings to create the next revision. Both are unversioned API routes behind the existing `/api/v1` web gateway.

`GET /entities/{entity_ref}/intelligence` requires `world_as_of` and `belief_as_of`, accepts `policy_revision`, and returns country connections with source evidence and fact paths. Indirect connections are bounded to two relationship hops and do not transfer a rating to the researched entity. Shared designation authorities or country nodes do not create indirect exposure. Legacy sourced jurisdiction metadata is labeled “Recorded jurisdiction”; a more specific connection such as headquarters requires explicit evidence.

## Research and relationships

Research supports Company, Person or Any targets, an optional selected entity reference, and identity, roles, ownership, transactions, business, sanctions, enforcement and country focuses. The reference provides context, not identity evidence. Person research preserves namesake ambiguity and concentrates on public professional identities. Nothing schedules a refresh or launches paid research automatically.

Sanctions focus discovers original publications from US OFAC, EU legal publications, the current UK Sanctions List, and the UN Security Council. Documents still pass through Source admission, preservation, and independent adjudication. Coverage reports distinguish retrieved documents, unsuccessful retrieval and authorities not checked, with timestamps and URLs. This is targeted research, not exhaustive bulk list screening; neither missing findings nor successful retrieval is an all-clear. Existing source approval and budget controls still apply.

New relationships include acquisitions, investments, asset sales, financing, loans, payments, supplies, country ties and official enforcement actions. Claims now retain the typed role, monetary, transaction, authority, case and proceeding qualifiers already needed by the inspector. Source transaction/case references distinguish events between the same parties. An announced acquisition can be a transaction fact, but cannot create ownership. Missing required qualifiers and allegations presented as penalties are rejected by the commit boundary. A fine is not proof of payment, and an absent record is not evidence of retirement.

The inspector separates sanctions/fines from user country policy, renders known details with dates and citations, and provides identity-aware research links. Shared local SVG icons identify all nine entity types in search, graph, inspector and printable connection tables. CSV exports append relationship details without changing the existing first eight columns; printable exports include country policy revision and evidence.

## Verification

Use disposable databases and retained fixtures. Relevant tests include `test_intelligence.py` (PostgreSQL commits, revisions and privileges), `test_country_risk.py`, `test_official_research.py`, `test_intelligence_api.py`, and Playwright `intelligence.spec.ts` and `demo-mode.spec.ts`. Existing research, prepared-change, contract and browser regression suites remain applicable.
