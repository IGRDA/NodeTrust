# CON-007 — No fabricated data, ever

**Status:** Binding · **Enforced at:** Schema + commit functions

## Rule
The system never invents a value to fill a field.

| Unknown | Correct representation | Never |
|---|---|---|
| Ownership percentage | `null` + `percentage_unknown_reason` | `0`, an average, a guess |
| Date | `null` + `date_unknown_reason` | `fetched_at` as a proxy |
| Entity identity | `placeholder` or `candidate` state | An invented name |
| Resolution outcome | `abstain` | A coin-flip merge |
| Exposure with unknown segments | An interval | A point estimate |

## Enforcement
Commit functions reject facts with fabricated-looking fills; schemas make `null` legal and
sentinel values illegal; T0 invariants catch the rest.

## Why this is a constraint and not a preference
Every downstream number — exposure, the 50%-rule closure, the daily-increment metric —
propagates whatever it is given. One invented percentage silently corrupts an entire
ownership closure and every score computed from it. Representing the unknown is cheaper than
detecting the fabrication later.
