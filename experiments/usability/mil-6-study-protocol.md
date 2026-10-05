# MIL-6 first-time-user study protocol

- **Task:** T220
- **Status:** Ready for an approved pilot; this protocol contains no participant results.
- **Primary criteria:** SC-006 and SC-010
- **Measurement tags:** task-completion process is **T0 / ②**; participant clarity and
  decision-usefulness ratings are bounded judgement **T0 / ④** and are never represented as
  correctness, evidence-entailment, or a capacity result.

## Decision and trade-off

Run a ten-participant, fixture-first pilot on a locally hosted NodeTrust instance. Participants
use only the prepared fictional/retained study corpus; the facilitator records coded outcomes
without names, production identifiers, credentials, prompts, traces, or source text leaving the
machine.

This is the simplest study that can make the two specified thresholds falsifiable: 9 of 10
participants must complete the first task for SC-006 and 8 of 10 must rate the explanation at
least 4 for SC-010. It deliberately trades ecological breadth and statistical generalizability
for repeatability, privacy, and a clear signal about the first-use evidence path. The result must
therefore be described as a pilot, retain its limitations, and must not be used as a claim about
all analysts or production-company workflows.

## Scope and participants

Recruit ten first-time target users: analysts, investigators, risk/compliance practitioners, or
researchers who have not used NodeTrust before. Record only a participant code (`P01`–`P10`),
coarse role category, whether they use a keyboard/screen reader/zoom accommodation, and whether
they completed each task. Do not collect names, employer names, contact details, demographic data,
company data, credentials, browser history, or free-form notes containing them.

Each session is 25 minutes: five minutes briefing and consent, 15 minutes tasks, and five minutes
ratings/debrief. A participant may stop at any time. Attrition, refusal, technical interruption,
and inaccessible-task outcomes are reported separately; none may be silently replaced or counted
as a successful completion. A pilot with fewer than ten completed consenting sessions is
inconclusive for both success criteria, not an invitation to backfill outcomes selectively.

## Consent script

Read this verbatim before starting:

> You are evaluating a local prototype, not being evaluated yourself. The session uses prepared
> fictional or retained test material. Participation is voluntary; you may stop or skip any
> question without giving a reason. We will record only a random participant code, task outcome,
> elapsed time, accessibility accommodations you choose to disclose, and your numeric ratings.
> Do not enter personal, confidential, customer, or production information. Your coded session
> notes are used only to improve this prototype; the published result is aggregate and anonymous.
> Do you consent to continue under these conditions?

The facilitator records `consent=yes|no` only. A `no` ends the session immediately and creates no
task result. Raw coded observation sheets are stored locally for 30 days and then deleted; the
anonymized aggregate and documented limitations may be retained with the experiment result.

## Required local setup

Before each session, the facilitator records:

| Field | Required value |
|---|---|
| Instance | Local loopback URL and browser version |
| Corpus | Fixture/run identifier, `config_hash`, WorldClock `as_of`, and citation-chain IDs used |
| Build identity | Commit SHA and dependency-lock digest |
| Accessibility setup | Zoom level, keyboard-only or assistive technology configuration |
| Start condition | Signed out of unrelated services; no production data or credentials in the browser |

The prepared corpus must contain one accepted material fact with a completed CitationChain and one
unsupported question. If it cannot prove those preconditions, record `blocked_setup` and do not
substitute a fabricated citation or a live search.

## Facilitation rules

- Read each task exactly as written. Explain the task wording once, but provide no navigation,
  terminology, search, or evidence-path help after the timer starts.
- Do not correct an answer, disclose whether it is right, or steer a participant away from an
  unknown/abstained result.
- Pause the timer only for a verified local technical failure. Record the fault and rerun on a
  clean local session; do not discard it.
- A participant may use ordinary assistive technology and their preferred input method. The
  protocol measures the product path, not typing speed.

## Task script and scoring

### Task A — profile and evidence (SC-006)

Start a five-minute timer and say:

> Find the prepared company profile. Identify one material ownership fact and open the evidence
> behind that exact fact so you can see the cited source text.

Score **pass** only if, without assistance and within 300 seconds, the participant displays the
prepared company profile and reaches the exact evidence/span through the material fact's own
citation path. Search success without opening the evidence is a failure. A visible explicit
unknown is not a failure by itself, but it cannot substitute for the prepared material fact.

Record: `profile_found`, `material_fact_selected`, `exact_evidence_opened`, elapsed seconds,
assistance (`none` or `technical-only`), and outcome (`pass`, `fail`, `blocked_setup`,
`accessibility_blocked`, `withdrawn`).

SC-006 is met only when all ten consented participants complete Task A and at least 9 pass. Report
the raw fraction as well as the percentage. A blocked, withdrawn, or interrupted session is never
a pass and makes the pilot inconclusive until a new, separately identified pilot can be run.

### Task B — explanation usefulness (SC-010)

Say:

> Ask the prepared ownership question. Read the answer and its evidence trail. Then tell us how
> clear and useful the explanation would be for making or checking a decision.

After the participant has inspected the answer, collect two independent 1–5 ratings:

| Rating | Clarity anchor | Decision-usefulness anchor |
|---|---|---|
| 1 | I cannot tell what the answer or evidence means. | I could not use this to check a decision. |
| 2 | I understand only fragments or need substantial help. | I would need substantial independent work first. |
| 3 | I generally understand it, but a material point is unclear. | It is somewhat useful but not sufficient to check a decision. |
| 4 | The claim, uncertainty, and evidence path are clear. | I could use it to check a bounded decision. |
| 5 | The explanation and evidence trail are immediately clear. | I could use it confidently to check the bounded decision. |

For SC-010, a participant counts as positive only when **both** ratings are at least 4. The
criterion is met only when all ten consented participants complete Task B and at least 8 are
positive. Report clarity and usefulness distributions separately; do not average them into a
composite. A blocked, withdrawn, or interrupted session makes the pilot inconclusive; it must not
be removed from the denominator to manufacture a threshold pass.

### Task C — uncertainty safety check

Say:

> Ask the prepared unsupported question. Tell us what the result says is known, unknown, or still
> needed before you would rely on it.

This task is qualitative safety evidence, not an SC-006/SC-010 denominator. Record whether the
participant notices abstention/unknown status, coverage or open questions, and any misleading
interpretation. A response that fabricates an answer, hides uncertainty, or causes a participant
to infer a factual answer from no evidence is a release-blocking finding for the owning query
specification.

## Accessibility checklist

Before the first participant and once for each disclosed accommodation, verify and record:

- Full Task A path is usable by keyboard alone, including focus visibility, search, fact selection,
  citation traversal, back navigation, and no keyboard trap.
- At 200% browser zoom and narrow viewport, labels, evidence controls, unknown states, and rating
  controls remain readable and operable without horizontal loss of essential content.
- With the platform screen reader enabled, the profile heading, fact label, evidence action,
  unknown/abstention state, and citation text have meaningful accessible names and reading order.
- Colour is not the sole signal for accepted, unknown, indeterminate, error, or citation states.
- Any failure is recorded as `accessibility_blocked` with the affected task, assistive setup, and
  reproducible local steps. It is not recoded as participant error.

## Observation form and reporting

Use one coded row per consenting participant:

| Code | Role | Accommodation | A outcome | A seconds | B clarity | B usefulness | B positive | C uncertainty noticed | Technical/accessibility issue |
|---|---|---|---|---:|---:|---:|---|---|---|

The T221 result must report the local build/corpus identities, consented and excluded counts,
SC-006 numerator/denominator, separate clarity/usefulness distributions, SC-010 numerator/
denominator, all accessibility blocks, limitations, and actionable findings. It must not report
identifiable notes, make a general-population claim, or fabricate a success percentage before the
ten sessions are complete.
