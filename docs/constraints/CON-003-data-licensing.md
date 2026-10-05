# CON-003 — Source licensing and redistribution

**Status:** Binding · **Enforced at:** Per-dataset record + review

## Rule
Every dataset records its licence and its redistribution terms before it is used, in
`sources.licence` with a link to the terms.

| Source | Terms |
|---|---|
| OpenSanctions | Open licence with attribution; **commercial redistribution is restricted**. Held in the sealed repo, used only for scoring, never redistributed. |
| GLEIF | CC0. Free use and redistribution. |
| SEC EDGAR | US public domain. Rate-limit and User-Agent requirements apply. |
| OFAC / EU / UK OFSI lists | Government publications; check per-jurisdiction reuse terms. |
| UK Companies House | Free API under terms; attribution required. |
| Web pages | Fair-dealing quotation of spans as evidence, with attribution and a link. Never wholesale republication. |

## Evidence spans versus republication
Storing a document version locally for verification is retention, not publication. Displaying
a **quoted span with attribution and a link** is citation. Serving a full retrieved document
to users would be republication and is out of scope.
