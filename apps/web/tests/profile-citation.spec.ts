import { expect, test, type Page, type Route } from "playwright/test";

test.use({ video: "on" });

const ENTITY_ID = "11111111-1111-4111-8111-111111111111";
const OBJECT_ID = "22222222-2222-4222-8222-222222222222";
const FACT_ID = "33333333-3333-4333-8333-333333333333";
const CITATION_CHAIN_ID = "44444444-4444-4444-8444-444444444444";
const UNREFERENCED_CITATION_CHAIN_ID =
  "dddddddd-dddd-4ddd-8ddd-dddddddddddd";
const DECISION_ID = "55555555-5555-4555-8555-555555555555";
const CLAIM_ID = "66666666-6666-4666-8666-666666666666";
const EVIDENCE_ID = "77777777-7777-4777-8777-777777777777";
const DOCUMENT_VERSION_ID = "88888888-8888-4888-8888-888888888888";
const CHECKED_SOURCE_ID = "99999999-9999-4999-8999-999999999999";
const OVERDUE_SOURCE_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const RUN_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const ASSERTION_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";

const AS_OF = "2025-01-31T12:00:00Z";
const RECORDED_FROM = "2025-01-15T09:30:00Z";
const STATEMENT = "Aurora Holdings S.A. owns Northstar Maritime Ltd.";
const UNKNOWN_REASON =
  "The filing confirms ownership but does not disclose a percentage.";
const UNRESOLVED_COVERAGE = "Beneficial ownership percentage not disclosed";

// The emoji is one Unicode code point but two UTF-16 code units. A UI that applies
// JavaScript string offsets directly will therefore highlight the wrong text.
const DOCUMENT_TEXT =
  "Intro 😀 cafe\u0301 — Aurora Holdings S.A. owns Northstar Maritime Ltd. since 2022.";
const START_OFFSET = 16;
const END_OFFSET = 65;

const EXPLANATION_REQUEST =
  `/api/v1/facts/${FACT_ID}/explanation?version=1`;
const RETAINED_CONTENT_REQUEST =
  `/api/v1/facts/${FACT_ID}/versions/1/evidence/${EVIDENCE_ID}/content`;

function requestTarget(route: Route): string {
  const url = new URL(route.request().url());
  return `${url.pathname}${url.search}`;
}

async function rejectLegacyProvenanceEndpoints(
  page: Page,
  legacyRequests: string[],
): Promise<void> {
  const rejectLegacyRequest = async (route: Route): Promise<void> => {
    legacyRequests.push(requestTarget(route));
    await route.fulfill({
      status: 410,
      contentType: "application/json",
      body: JSON.stringify({ detail: "Legacy provenance endpoint is forbidden" }),
    });
  };

  await page.route("**/api/v1/citation-chains/**", rejectLegacyRequest);
  await page.route(
    "**/api/v1/document-versions/*/content**",
    rejectLegacyRequest,
  );
}

const profileResult = {
  document_type: "PROFILE_RESULT",
  schema_version: "1.0.0",
  entity_ref: ENTITY_ID,
  as_of: AS_OF,
  accepted_facts: [
    {
      fact: {
        fact_id: FACT_ID,
        version_no: 1,
        subject_id: ENTITY_ID,
        predicate: "owns",
        object_id: OBJECT_ID,
        qualifiers: {
          percentage: null,
          percentage_unknown_reason: UNKNOWN_REASON,
        },
        valid_from: "2022-06-01",
        valid_to: null,
        date_unknown_reason: null,
        recorded_from: RECORDED_FROM,
        recorded_to: null,
        status: "accepted",
        change_op: "create",
        evidence_ids: [EVIDENCE_ID],
        independence_groups: ["official-registry-filing"],
        confidence: 0.92,
        last_verified_at: "2025-01-15T09:30:00Z",
        retirement_evidence_id: null,
        policy_version: "policy-2025-01",
        extractor_version: "extractor-1.0.0",
        taxonomy_version: "taxonomy-1.0.0",
        run_id: RUN_ID,
      },
      citation_chain_refs: [CITATION_CHAIN_ID],
    },
  ],
  unknowns: [
    {
      field: "ownership.percentage",
      value: null,
      reason: UNKNOWN_REASON,
    },
  ],
  coverage: {
    sources_checked: [CHECKED_SOURCE_ID],
    sources_overdue: [OVERDUE_SOURCE_ID],
    unresolved: [UNRESOLVED_COVERAGE],
  },
};

const citationChain = {
  schema_version: "1.0.0",
  citation_chain_id: CITATION_CHAIN_ID,
  chain_digest: "1".repeat(64),
  as_of: AS_OF,
  belief_as_of: AS_OF,
  assertion: {
    assertion_id: ASSERTION_ID,
    text: STATEMENT,
    rendering: "{{subject}} owns {{object}}",
    fact_id: FACT_ID,
    fact_version_no: 1,
  },
  fact: {
    fact_id: FACT_ID,
    version_no: 1,
    decision_id: DECISION_ID,
    run_id: RUN_ID,
    valid_from: "2022-06-01",
    valid_to: null,
    date_unknown_reason: null,
    recorded_from: RECORDED_FROM,
    recorded_to: null,
    evidence_ids: [EVIDENCE_ID],
  },
  decision: {
    decision_id: DECISION_ID,
    fact_id: FACT_ID,
    fact_version_no: 1,
    claim_id: CLAIM_ID,
    run_id: RUN_ID,
    decided_at: RECORDED_FROM,
    disposition: "accept",
  },
  claim: {
    claim_id: CLAIM_ID,
    run_id: RUN_ID,
    semantic_digest: "2".repeat(64),
    evidence_ids: [EVIDENCE_ID],
  },
  evidence_spans: [
    {
      evidence_id: EVIDENCE_ID,
      document_version_id: DOCUMENT_VERSION_ID,
      start_offset: START_OFFSET,
      end_offset: END_OFFSET,
      offset_coordinate_system: "unicode_code_point",
      offset_interval: "half_open",
      quoted_text: STATEMENT,
      content_trust: "untrusted_source_text",
      verdict: "entailed",
    },
  ],
  document_versions: [
    {
      document_version_id: DOCUMENT_VERSION_ID,
      source_id: CHECKED_SOURCE_ID,
      content_digest: `sha256:${"3".repeat(64)}`,
      blob_ref: `blob:sha256:${"3".repeat(64)}`,
      published_at: "2022-06-03T08:00:00Z",
      published_at_unknown_reason: null,
      fetched_at: "2025-01-15T09:00:00Z",
    },
  ],
  sources: [
    {
      source_id: CHECKED_SOURCE_ID,
      source_key: "official-registry",
      source_version: 1,
      name: "Official Commercial Registry",
      producer_use: "evidence",
    },
  ],
  run: {
    run_id: RUN_ID,
    config_hash: "4".repeat(64),
    run_envelope_digest: `sha256:${"5".repeat(64)}`,
    world_clock_as_of: AS_OF,
    state: "completed",
  },
};

test("t345_beh_020 PROFILE traverses its accepted fact through scoped retained evidence", async ({
  page,
}) => {
  let requestedAsOf: string | null = null;
  const explanationRequests: string[] = [];
  const retainedContentRequests: string[] = [];
  const legacyRequests: string[] = [];

  await page.route(`**/api/v1/profiles/${ENTITY_ID}**`, async (route) => {
    requestedAsOf = new URL(route.request().url()).searchParams.get("as_of");
    await route.fulfill({ json: profileResult });
  });
  await page.route(
    "**/api/v1/facts/*/explanation**",
    async (route) => {
      const target = requestTarget(route);
      explanationRequests.push(target);
      if (target !== EXPLANATION_REQUEST) {
        await route.fulfill({ status: 404 });
        return;
      }
      await route.fulfill({ json: citationChain });
    },
  );
  await page.route(
    "**/api/v1/facts/*/versions/*/evidence/*/content**",
    async (route) => {
      const target = requestTarget(route);
      retainedContentRequests.push(target);
      if (target !== RETAINED_CONTENT_REQUEST) {
        await route.fulfill({ status: 404 });
        return;
      }
      await route.fulfill({
        body: DOCUMENT_TEXT,
        contentType: "text/plain; charset=utf-8",
      });
    },
  );
  await rejectLegacyProvenanceEndpoints(page, legacyRequests);

  const baseUrl =
    process.env.NODETRUST_WEB_BASE_URL ?? "http://127.0.0.1:4173";
  await page.goto(
    `${baseUrl}/?entity_ref=${ENTITY_ID}&as_of=${encodeURIComponent(AS_OF)}`,
  );

  await expect
    .poll(
      () => ({
        explanationRequests: [...explanationRequests],
        legacyRequests: [...legacyRequests],
      }),
      {
        message:
          "PROFILE must resolve its accepted fact/version through the scoped explanation boundary and no legacy provenance endpoint",
        timeout: 5_000,
      },
    )
    .toEqual({
      explanationRequests: [EXPLANATION_REQUEST],
      legacyRequests: [],
    });

  await expect(
    page.getByRole("heading", { name: "Company profile", level: 1 }),
  ).toBeVisible();
  await expect(page.getByText(ENTITY_ID, { exact: true })).toBeVisible();
  await expect(page.getByText(AS_OF, { exact: true })).toBeVisible();
  expect(requestedAsOf).toBe(AS_OF);

  const acceptedFact = page.getByRole("article", {
    name: `Accepted fact: ${STATEMENT}`,
  });
  await expect(acceptedFact).toContainText(STATEMENT);
  await expect(acceptedFact).toContainText("Confidence 92%");
  await expect(acceptedFact).toContainText("Valid from 2022-06-01");
  await expect(acceptedFact).toContainText(`Recorded from ${RECORDED_FROM}`);

  const unknown = page.getByRole("group", {
    name: "Unknown ownership percentage",
  });
  await expect(unknown).toContainText("Unknown");
  await expect(unknown).toContainText(UNKNOWN_REASON);
  await expect(unknown).not.toContainText(/\b0(?:\.0+)?%\b/);

  const coverage = page.getByRole("region", { name: "Coverage" });
  await expect(coverage).toContainText(`Checked ${CHECKED_SOURCE_ID}`);
  await expect(coverage).toContainText(`Overdue ${OVERDUE_SOURCE_ID}`);
  await expect(coverage).toContainText(`Unresolved ${UNRESOLVED_COVERAGE}`);

  await acceptedFact
    .getByRole("button", { name: "Explain this fact" })
    .click();

  const explanation = page.getByRole("dialog", {
    name: `Evidence for ${STATEMENT}`,
  });
  await expect(explanation).toBeVisible();

  const expectedChain: ReadonlyArray<readonly [string, string]> = [
    ["Accepted fact", `${FACT_ID} version 1`],
    ["Decision", `${DECISION_ID} accept`],
    ["Claim", CLAIM_ID],
    ["Evidence", EVIDENCE_ID],
    ["Document version", DOCUMENT_VERSION_ID],
    ["Source", `Official Commercial Registry ${CHECKED_SOURCE_ID}`],
    ["Research run", `${RUN_ID} completed`],
  ];
  for (const [step, identity] of expectedChain) {
    const chainStep = explanation.getByRole("group", { name: step });
    await expect(chainStep).toContainText(identity);
  }

  await expect(explanation).toContainText(
    `Unicode code points [${START_OFFSET}, ${END_OFFSET})`,
  );
  const retainedDocument = explanation.getByLabel("Retained document text");
  await expect(retainedDocument).toHaveText(DOCUMENT_TEXT);

  const highlighted = retainedDocument.locator("mark");
  await expect(highlighted).toHaveCount(1);
  await expect(highlighted).toHaveText(STATEMENT);

  const renderedSlice = await retainedDocument.evaluate((container) => {
    const mark = container.querySelector("mark");
    if (mark === null) {
      throw new Error("The retained document has no highlighted evidence span");
    }
    const beforeRange = document.createRange();
    beforeRange.selectNodeContents(container);
    beforeRange.setEndBefore(mark);
    return {
      documentText: container.textContent ?? "",
      before: beforeRange.toString(),
      highlighted: mark.textContent ?? "",
    };
  });

  expect(renderedSlice.documentText).toBe(DOCUMENT_TEXT);
  expect([...renderedSlice.before]).toHaveLength(START_OFFSET);
  expect([...renderedSlice.highlighted]).toHaveLength(
    END_OFFSET - START_OFFSET,
  );
  expect(
    [...renderedSlice.documentText].slice(START_OFFSET, END_OFFSET).join(""),
  ).toBe(renderedSlice.highlighted);
  expect(retainedContentRequests).toEqual([RETAINED_CONTENT_REQUEST]);
  expect(legacyRequests).toEqual([]);
});

test("t345_beh_020 rejects an explanation not referenced by the selected PROFILE fact", async ({
  page,
}) => {
  const explanationRequests: string[] = [];
  const retainedContentRequests: string[] = [];
  const legacyRequests: string[] = [];
  const unreferencedExplanation = {
    ...citationChain,
    citation_chain_id: UNREFERENCED_CITATION_CHAIN_ID,
  };

  await page.route(`**/api/v1/profiles/${ENTITY_ID}**`, async (route) => {
    await route.fulfill({ json: profileResult });
  });
  await page.route(
    "**/api/v1/facts/*/explanation**",
    async (route) => {
      const target = requestTarget(route);
      explanationRequests.push(target);
      if (target !== EXPLANATION_REQUEST) {
        await route.fulfill({ status: 404 });
        return;
      }
      await route.fulfill({ json: unreferencedExplanation });
    },
  );
  await page.route(
    "**/api/v1/facts/*/versions/*/evidence/*/content**",
    async (route) => {
      retainedContentRequests.push(requestTarget(route));
      await route.fulfill({
        body: DOCUMENT_TEXT,
        contentType: "text/plain; charset=utf-8",
      });
    },
  );
  await rejectLegacyProvenanceEndpoints(page, legacyRequests);

  const baseUrl =
    process.env.NODETRUST_WEB_BASE_URL ?? "http://127.0.0.1:4173";
  await page.goto(
    `${baseUrl}/?entity_ref=${ENTITY_ID}&as_of=${encodeURIComponent(AS_OF)}`,
  );

  await expect
    .poll(
      () => ({
        explanationRequests: [...explanationRequests],
        legacyRequests: [...legacyRequests],
      }),
      {
        message:
          "PROFILE must request the selected accepted fact/version before validating its citation reference",
        timeout: 5_000,
      },
    )
    .toEqual({
      explanationRequests: [EXPLANATION_REQUEST],
      legacyRequests: [],
    });

  await expect(page.getByRole("alert")).toContainText(
    /citation chain.*not referenced.*accepted fact/i,
  );
  await expect(page.getByLabel("Retained document text")).toHaveCount(0);
  expect(retainedContentRequests).toEqual([]);
  expect(legacyRequests).toEqual([]);
});
