# resolution

Entity resolution. The highest-risk subsystem: a false merge contaminates everything attached to both entities.

## Owns
- Strong-identifier matching, candidate generation, contextual comparison
- Three-outcome decisions: merge | distinct | abstain, each with recorded evidence
- Multilingual aliases, ICU transliteration keys, script/language tagging
- Placeholder -> candidate -> resolved promotion
- Auto-generated alias-invariance and collision test suites

## Does not own
- Merging on name similarity alone, ever.
- Using a domain or website as an identity key.
- Letting embeddings make the final decision. They retrieve candidates only.
