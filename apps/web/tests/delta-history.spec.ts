import { expect, test } from "playwright/test";

test.use({ video: "on" });

const ENTITY_ID = "11111111-1111-4111-8111-111111111111";
const CREATED_FACT_ID = "22222222-2222-4222-8222-222222222222";
const REINTERPRETED_FACT_ID = "33333333-3333-4333-8333-333333333333";
const CREATED_CHANGE_ID = "44444444-4444-4444-8444-444444444444";
const REINTERPRETED_CHANGE_ID = "55555555-5555-4555-8555-555555555555";
const CREATED_EVIDENCE_ID = "66666666-6666-4666-8666-666666666666";
const RETAINED_EVIDENCE_ID = "77777777-7777-4777-8777-777777777777";
const DOCUMENT_VERSION_ID = "88888888-8888-4888-8888-888888888888";
const SOURCE_ID = "99999999-9999-4999-8999-999999999999";
const NON_SELECTED_EVIDENCE_ID =
  "10101010-1010-4010-8010-101010101010";
const NON_SELECTED_DOCUMENT_VERSION_ID =
  "12121212-1212-4212-8212-121212121212";
const NON_SELECTED_SOURCE_ID = "13131313-1313-4313-8313-131313131313";
const UNMATCHED_CITATION_FACT_ID = "14141414-1414-4414-8414-141414141414";
const REINTERPRETED_DOCUMENT_VERSION_ID =
  "15151515-1515-4515-8515-151515151515";
const REINTERPRETED_SOURCE_ID = "16161616-1616-4616-8616-161616161616";
const REINTERPRETED_DECISION_ID =
  "17171717-1717-4717-8717-171717171717";
const REINTERPRETED_CLAIM_ID = "18181818-1818-4818-8818-181818181818";
const REINTERPRETED_RUN_ID = "19191919-1919-4919-8919-191919191919";
const REINTERPRETED_ASSERTION_ID =
  "20202020-2020-4020-8020-202020202020";
const OVERDUE_SOURCE_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DECISION_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const CLAIM_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const RUN_ID = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";
const ASSERTION_ID = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee";

const FROM = "2025-02-05T00:00:00Z";
const TO = "2025-02-06T00:00:00Z";
const WORLD_EFFECTIVE_AT = "2022-06-01T00:00:00Z";
const DISCOVERED_AT = "2025-02-05T09:30:00Z";
const REINTERPRETED_EFFECTIVE_AT = "2024-12-01T00:00:00Z";
const REINTERPRETED_AT = "2025-02-05T14:20:00Z";
const UNRESOLVED_SUBJECT = "beneficial-owner-of-northstar";
const UNRESOLVED_REASON = "Beneficial ownership percentage not disclosed";
const STATEMENT = "Aurora Holdings S.A. owns Northstar Maritime Ltd.";
const NON_SELECTED_STATEMENT =
  "An unrelated registry filing remains independently supported.";
const REINTERPRETED_STATEMENT =
  "Northstar Maritime Ltd. remains governed by policy 2025-02.";
const REINTERPRETED_DOCUMENT_TEXT =
  `${REINTERPRETED_STATEMENT} Retained for audit.`;

// The emoji is one Unicode code point but two UTF-16 code units. A UI that applies
// JavaScript string offsets directly will therefore highlight the wrong text.
const DOCUMENT_TEXT =
  "Intro 😀 cafe\u0301 — Aurora Holdings S.A. owns Northstar Maritime Ltd. since 2022.";
const START_OFFSET = 16;
const END_OFFSET = 65;

const scope = {
  entity_refs: [ENTITY_ID],
  predicate_ids: [],
  jurisdictions: [],
};

const coverage = {
  checked_source_ids: [SOURCE_ID],
  overdue_source_ids: [OVERDUE_SOURCE_ID],
  unresolved: [
    {
      subject_ref: UNRESOLVED_SUBJECT,
      reason: UNRESOLVED_REASON,
    },
  ],
};

const deltaResult = {
  kind: "delta_result",
  from: FROM,
  to: TO,
  temporal_view: "belief",
  scope,
  outcome: "changes",
  changes: [
    {
      change_id: CREATED_CHANGE_ID,
      change_type: "created",
      fact_before: null,
      fact_after: {
        fact_id: CREATED_FACT_ID,
        version_no: 1,
      },
      cause: "new_evidence",
      evidence_added: [CREATED_EVIDENCE_ID],
      citations: [
        {
          fact_id: CREATED_FACT_ID,
          evidence_id: CREATED_EVIDENCE_ID,
        },
      ],
      detected_at: DISCOVERED_AT,
      effective_at: WORLD_EFFECTIVE_AT,
      effective_at_unknown_reason: null,
      policy_version: "policy-2025-01",
      extractor_version: "extractor-1.0.0",
    },
    {
      change_id: REINTERPRETED_CHANGE_ID,
      change_type: "superseded",
      fact_before: {
        fact_id: REINTERPRETED_FACT_ID,
        version_no: 1,
      },
      fact_after: {
        fact_id: REINTERPRETED_FACT_ID,
        version_no: 2,
      },
      cause: "policy_change",
      evidence_added: [],
      citations: [
        {
          fact_id: REINTERPRETED_FACT_ID,
          evidence_id: RETAINED_EVIDENCE_ID,
        },
      ],
      detected_at: REINTERPRETED_AT,
      effective_at: REINTERPRETED_EFFECTIVE_AT,
      effective_at_unknown_reason: null,
      policy_version: "policy-2025-02",
      extractor_version: "extractor-1.0.0",
    },
  ],
  unknowns: [],
  coverage,
};

const citationChain = {
  schema_version: "1.0.0",
  citation_chain_id: "ffffffff-ffff-4fff-8fff-ffffffffffff",
  chain_digest: "1".repeat(64),
  as_of: TO,
  belief_as_of: TO,
  assertion: {
    assertion_id: ASSERTION_ID,
    text: STATEMENT,
    rendering: "{{subject}} owns {{object}}",
    fact_id: CREATED_FACT_ID,
    fact_version_no: 1,
  },
  fact: {
    fact_id: CREATED_FACT_ID,
    version_no: 1,
    decision_id: DECISION_ID,
    run_id: RUN_ID,
    valid_from: "2022-06-01",
    valid_to: null,
    date_unknown_reason: null,
    recorded_from: DISCOVERED_AT,
    recorded_to: null,
    evidence_ids: [NON_SELECTED_EVIDENCE_ID, CREATED_EVIDENCE_ID],
  },
  decision: {
    decision_id: DECISION_ID,
    fact_id: CREATED_FACT_ID,
    fact_version_no: 1,
    claim_id: CLAIM_ID,
    run_id: RUN_ID,
    decided_at: DISCOVERED_AT,
    disposition: "accept",
  },
  claim: {
    claim_id: CLAIM_ID,
    run_id: RUN_ID,
    semantic_digest: "2".repeat(64),
    evidence_ids: [NON_SELECTED_EVIDENCE_ID, CREATED_EVIDENCE_ID],
  },
  evidence_spans: [
    {
      evidence_id: NON_SELECTED_EVIDENCE_ID,
      document_version_id: NON_SELECTED_DOCUMENT_VERSION_ID,
      start_offset: 0,
      end_offset: NON_SELECTED_STATEMENT.length,
      offset_coordinate_system: "unicode_code_point",
      offset_interval: "half_open",
      quoted_text: NON_SELECTED_STATEMENT,
      content_trust: "untrusted_source_text",
      verdict: "entailed",
    },
    {
      evidence_id: CREATED_EVIDENCE_ID,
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
      document_version_id: NON_SELECTED_DOCUMENT_VERSION_ID,
      source_id: NON_SELECTED_SOURCE_ID,
      content_digest: `sha256:${"6".repeat(64)}`,
      blob_ref: `blob:sha256:${"6".repeat(64)}`,
      published_at: "2022-05-20T08:00:00Z",
      published_at_unknown_reason: null,
      fetched_at: "2025-02-05T08:45:00Z",
    },
    {
      document_version_id: DOCUMENT_VERSION_ID,
      source_id: SOURCE_ID,
      content_digest: `sha256:${"3".repeat(64)}`,
      blob_ref: `blob:sha256:${"3".repeat(64)}`,
      published_at: "2022-06-03T08:00:00Z",
      published_at_unknown_reason: null,
      fetched_at: "2025-02-05T09:00:00Z",
    },
  ],
  sources: [
    {
      source_id: NON_SELECTED_SOURCE_ID,
      source_key: "unrelated-registry",
      source_version: 1,
      name: "Unrelated Commercial Registry",
      producer_use: "evidence",
    },
    {
      source_id: SOURCE_ID,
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
    world_clock_as_of: TO,
    state: "completed",
  },
};

const reinterpretedCitationChain = {
  ...citationChain,
  citation_chain_id: "21212121-2121-4121-8121-212121212121",
  chain_digest: "7".repeat(64),
  assertion: {
    ...citationChain.assertion,
    assertion_id: REINTERPRETED_ASSERTION_ID,
    text: REINTERPRETED_STATEMENT,
    fact_id: REINTERPRETED_FACT_ID,
    fact_version_no: 2,
  },
  fact: {
    ...citationChain.fact,
    fact_id: REINTERPRETED_FACT_ID,
    version_no: 2,
    decision_id: REINTERPRETED_DECISION_ID,
    run_id: REINTERPRETED_RUN_ID,
    evidence_ids: [RETAINED_EVIDENCE_ID],
  },
  decision: {
    ...citationChain.decision,
    decision_id: REINTERPRETED_DECISION_ID,
    fact_id: REINTERPRETED_FACT_ID,
    fact_version_no: 2,
    claim_id: REINTERPRETED_CLAIM_ID,
    run_id: REINTERPRETED_RUN_ID,
  },
  claim: {
    ...citationChain.claim,
    claim_id: REINTERPRETED_CLAIM_ID,
    run_id: REINTERPRETED_RUN_ID,
    semantic_digest: "8".repeat(64),
    evidence_ids: [RETAINED_EVIDENCE_ID],
  },
  evidence_spans: [
    {
      evidence_id: RETAINED_EVIDENCE_ID,
      document_version_id: REINTERPRETED_DOCUMENT_VERSION_ID,
      start_offset: 0,
      end_offset: [...REINTERPRETED_STATEMENT].length,
      offset_coordinate_system: "unicode_code_point",
      offset_interval: "half_open",
      quoted_text: REINTERPRETED_STATEMENT,
      content_trust: "untrusted_source_text",
      verdict: "entailed",
    },
  ],
  document_versions: [
    {
      document_version_id: REINTERPRETED_DOCUMENT_VERSION_ID,
      source_id: REINTERPRETED_SOURCE_ID,
      content_digest: `sha256:${"9".repeat(64)}`,
      blob_ref: `blob:sha256:${"9".repeat(64)}`,
      published_at: "2024-12-01T08:00:00Z",
      published_at_unknown_reason: null,
      fetched_at: REINTERPRETED_AT,
    },
  ],
  sources: [
    {
      source_id: REINTERPRETED_SOURCE_ID,
      source_key: "policy-register",
      source_version: 1,
      name: "Official Policy Register",
      producer_use: "evidence",
    },
  ],
  run: {
    ...citationChain.run,
    run_id: REINTERPRETED_RUN_ID,
    config_hash: "a".repeat(64),
    run_envelope_digest: `sha256:${"b".repeat(64)}`,
  },
};

const baseUrl = process.env.NODETRUST_WEB_BASE_URL ?? "http://127.0.0.1:4173";

function historyUrl(): string {
  const query = new URLSearchParams({
    view: "delta",
    entity_ref: ENTITY_ID,
    from: FROM,
    to: TO,
    temporal_view: "belief",
  });
  return `${baseUrl}/?${query.toString()}`;
}

async function assertCoverage(page: import("playwright/test").Page): Promise<void> {
  const coverageRegion = page.getByRole("region", { name: "Coverage" });
  await expect(coverageRegion).toContainText(`Checked ${SOURCE_ID}`);
  await expect(coverageRegion).toContainText(`Overdue ${OVERDUE_SOURCE_ID}`);
  await expect(coverageRegion).toContainText(
    `Unresolved ${UNRESOLVED_SUBJECT}: ${UNRESOLVED_REASON}`,
  );
}

async function settleBrowserWork(
  page: import("playwright/test").Page,
): Promise<void> {
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
      }),
  );
}

test("t347_beh_023: DELTA traverses the exact cited evidence through fact provenance", async ({
  page,
}) => {
  let requestedFrom: string | null = null;
  let requestedTo: string | null = null;
  let requestedTemporalView: string | null = null;
  const explanationRequests: string[] = [];
  const unsupportedExplanationRequests: string[] = [];
  const contentRequests: string[] = [];
  const legacyContentRequests: string[] = [];

  await page.route(`**/api/v1/deltas/${ENTITY_ID}**`, async (route) => {
    const requestUrl = new URL(route.request().url());
    requestedFrom = requestUrl.searchParams.get("from");
    requestedTo = requestUrl.searchParams.get("to");
    requestedTemporalView = requestUrl.searchParams.get("temporal_view");
    await route.fulfill({ json: deltaResult });
  });
  await page.route(
    `**/api/v1/facts/${CREATED_FACT_ID}/explanation**`,
    async (route) => {
      const requestUrl = new URL(route.request().url());
      explanationRequests.push(requestUrl.href);
      const isSupportedRequest =
        requestUrl.pathname ===
          `/api/v1/facts/${CREATED_FACT_ID}/explanation` &&
        JSON.stringify([...requestUrl.searchParams.entries()]) ===
          JSON.stringify([["version", "1"]]);
      if (!isSupportedRequest) {
        unsupportedExplanationRequests.push(requestUrl.href);
        await route.abort("blockedbyclient");
        return;
      }
      await route.fulfill({ json: citationChain });
    },
  );
  await page.route(`**/api/v1/**/content**`, async (route) => {
    const requestUrl = new URL(route.request().url());
    contentRequests.push(requestUrl.href);
    if (requestUrl.pathname.startsWith("/api/v1/document-versions/")) {
      legacyContentRequests.push(requestUrl.href);
    }
    const exactContentPath =
      `/api/v1/facts/${CREATED_FACT_ID}/versions/1` +
      `/evidence/${CREATED_EVIDENCE_ID}/content`;
    if (requestUrl.pathname === exactContentPath && requestUrl.search === "") {
      await route.fulfill({
        body: DOCUMENT_TEXT,
        contentType: "text/plain; charset=utf-8",
      });
      return;
    }
    await route.abort("blockedbyclient");
  });

  await page.goto(historyUrl());

  await expect(
    page.getByRole("heading", { name: "Change history", level: 1 }),
  ).toBeVisible();
  expect(requestedFrom).toBe(FROM);
  expect(requestedTo).toBe(TO);
  expect(requestedTemporalView).toBe("belief");

  const discoveredChange = page.getByRole("article", {
    name: `Created fact ${CREATED_FACT_ID} version 1`,
  });
  await expect(discoveredChange).toContainText("Created");
  await expect(discoveredChange).toContainText(
    `World effective time ${WORLD_EFFECTIVE_AT}`,
  );
  await expect(discoveredChange).toContainText(
    `Belief detection time ${DISCOVERED_AT}`,
  );
  await expect(discoveredChange).toContainText("Cause New evidence");
  await expect(discoveredChange).toContainText("Policy policy-2025-01");
  await expect(discoveredChange).toContainText("Extractor extractor-1.0.0");

  const reinterpretedChange = page.getByRole("article", {
    name: `Superseded fact ${REINTERPRETED_FACT_ID} from version 1 to version 2`,
  });
  await expect(reinterpretedChange).toContainText("Superseded");
  await expect(reinterpretedChange).toContainText(
    `World effective time ${REINTERPRETED_EFFECTIVE_AT}`,
  );
  await expect(reinterpretedChange).toContainText(
    `Belief detection time ${REINTERPRETED_AT}`,
  );
  await expect(reinterpretedChange).toContainText("Cause Policy change");
  await expect(reinterpretedChange).toContainText("No new evidence added");
  await expect(reinterpretedChange).toContainText("Policy policy-2025-02");
  await expect(reinterpretedChange).toContainText("Extractor extractor-1.0.0");
  await expect(reinterpretedChange).toContainText(RETAINED_EVIDENCE_ID);

  await discoveredChange
    .getByRole("button", {
      name: `Open exact evidence ${CREATED_EVIDENCE_ID}`,
    })
    .click();

  await expect.poll(() => explanationRequests.length).toBe(1);
  expect(
    unsupportedExplanationRequests,
    "explanation accepts only the fact version query; evidence selection is client-side",
  ).toEqual([]);
  const explanationRequest = new URL(explanationRequests[0]);
  expect(explanationRequest.pathname).toBe(
    `/api/v1/facts/${CREATED_FACT_ID}/explanation`,
  );
  expect([...explanationRequest.searchParams.entries()]).toEqual([
    ["version", "1"],
  ]);

  await expect.poll(() => contentRequests.length).toBe(1);
  expect(
    legacyContentRequests,
    "retained evidence bytes must never use the legacy document-version route",
  ).toEqual([]);
  const contentRequest = new URL(contentRequests[0]);
  expect(contentRequest.pathname).toBe(
    `/api/v1/facts/${CREATED_FACT_ID}/versions/1` +
      `/evidence/${CREATED_EVIDENCE_ID}/content`,
  );
  expect(contentRequest.search).toBe("");

  const explanation = page.getByRole("dialog", {
    name: `Evidence ${CREATED_EVIDENCE_ID}`,
  });
  await expect(explanation).toBeVisible();
  await expect(explanation.getByRole("group", { name: "Accepted fact" })).toContainText(
    `${CREATED_FACT_ID} version 1`,
  );
  await expect(explanation.getByRole("group", { name: "Evidence" })).toContainText(
    CREATED_EVIDENCE_ID,
  );
  await expect(
    explanation.getByRole("group", { name: "Document version" }),
  ).toContainText(DOCUMENT_VERSION_ID);
  await expect(explanation.getByRole("group", { name: "Source" })).toContainText(
    `Official Commercial Registry ${SOURCE_ID}`,
  );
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

  await assertCoverage(page);
});

test("t360_beh_038: unmatched citation fails visibly without provenance requests", async ({
  page,
}) => {
  const mismatchedCitationResult = {
    ...deltaResult,
    changes: [
      {
        ...deltaResult.changes[0],
        citations: [
          {
            fact_id: UNMATCHED_CITATION_FACT_ID,
            evidence_id: CREATED_EVIDENCE_ID,
          },
        ],
      },
      deltaResult.changes[1],
    ],
  };
  const explanationRequests: string[] = [];
  const contentRequests: string[] = [];

  await page.route(`**/api/v1/deltas/${ENTITY_ID}**`, async (route) =>
    route.fulfill({ json: mismatchedCitationResult }),
  );
  await page.route(`**/api/v1/facts/**/explanation**`, async (route) => {
    explanationRequests.push(route.request().url());
    await route.abort("blockedbyclient");
  });
  await page.route(`**/api/v1/**/content**`, async (route) => {
    contentRequests.push(route.request().url());
    await route.abort("blockedbyclient");
  });

  await page.goto(historyUrl());

  const discoveredChange = page.getByRole("article", {
    name: `Created fact ${CREATED_FACT_ID} version 1`,
  });
  const reinterpretedChange = page.getByRole("article", {
    name: `Superseded fact ${REINTERPRETED_FACT_ID} from version 1 to version 2`,
  });
  await expect(discoveredChange).toBeVisible();
  await expect(reinterpretedChange).toBeVisible();

  await discoveredChange
    .getByRole("button", {
      name: `Open exact evidence ${CREATED_EVIDENCE_ID}`,
    })
    .click();

  const alert = page.getByRole("alert");
  await expect(alert).toBeVisible();
  await expect(alert).toContainText(/citation.+does not match (?:this|the) change/i);
  await expect(alert).toContainText(UNMATCHED_CITATION_FACT_ID);
  await expect(alert).toContainText(CREATED_EVIDENCE_ID);
  expect(explanationRequests).toEqual([]);
  expect(contentRequests).toEqual([]);

  const dismiss = alert.getByRole("button", { name: /dismiss|close/i });
  await expect(dismiss).toBeVisible();
  await dismiss.click();
  await expect(alert).not.toBeVisible();

  await expect(discoveredChange).toBeVisible();
  await expect(reinterpretedChange).toBeVisible();
  await assertCoverage(page);
});

test("t360_beh_038: closed explanation failure is visible and retryable", async ({
  page,
}) => {
  const explanationRequests: string[] = [];
  const contentRequests: string[] = [];

  await page.route(`**/api/v1/deltas/${ENTITY_ID}**`, async (route) =>
    route.fulfill({ json: deltaResult }),
  );
  await page.route(`**/api/v1/facts/**/explanation**`, async (route) => {
    explanationRequests.push(route.request().url());
    await route.fulfill({
      status: 503,
      json: { detail: "Retained evidence service unavailable" },
    });
  });
  await page.route(`**/api/v1/**/content**`, async (route) => {
    contentRequests.push(route.request().url());
    await route.abort("blockedbyclient");
  });

  await page.goto(historyUrl());

  const discoveredChange = page.getByRole("article", {
    name: `Created fact ${CREATED_FACT_ID} version 1`,
  });
  const reinterpretedChange = page.getByRole("article", {
    name: `Superseded fact ${REINTERPRETED_FACT_ID} from version 1 to version 2`,
  });
  await discoveredChange
    .getByRole("button", {
      name: `Open exact evidence ${CREATED_EVIDENCE_ID}`,
    })
    .click();

  await expect.poll(() => explanationRequests.length).toBe(1);
  const explanationRequest = new URL(explanationRequests[0]);
  expect(explanationRequest.pathname).toBe(
    `/api/v1/facts/${CREATED_FACT_ID}/explanation`,
  );
  expect([...explanationRequest.searchParams.entries()]).toEqual([
    ["version", "1"],
  ]);

  const alert = page.getByRole("alert");
  await expect(alert).toBeVisible();
  await expect(alert).toContainText(/evidence.+temporarily unavailable/i);
  await expect(alert).toContainText(CREATED_EVIDENCE_ID);
  expect(contentRequests).toEqual([]);

  const retry = alert.getByRole("button", { name: /retry|try again/i });
  await expect(retry).toBeVisible();
  await retry.click();
  await expect.poll(() => explanationRequests.length).toBe(2);
  await expect(alert).toBeVisible();
  expect(contentRequests).toEqual([]);

  await expect(discoveredChange).toBeVisible();
  await expect(reinterpretedChange).toBeVisible();
  await assertCoverage(page);
});

test("t367_beh_038: the latest citation selection wins when an earlier explanation resolves late", async ({
  page,
}) => {
  const explanationRequests: string[] = [];
  const contentRequests: string[] = [];
  let releaseCreatedExplanation = (): void => {};
  let createdExplanationFulfilled = false;
  const createdExplanationGate = new Promise<void>((resolve) => {
    releaseCreatedExplanation = resolve;
  });

  await page.route(`**/api/v1/deltas/${ENTITY_ID}**`, async (route) =>
    route.fulfill({ json: deltaResult }),
  );
  await page.route(`**/api/v1/facts/**/explanation**`, async (route) => {
    const requestUrl = new URL(route.request().url());
    explanationRequests.push(requestUrl.href);
    if (
      requestUrl.pathname ===
      `/api/v1/facts/${CREATED_FACT_ID}/explanation`
    ) {
      await createdExplanationGate;
      await route.fulfill({ json: citationChain });
      createdExplanationFulfilled = true;
      return;
    }
    if (
      requestUrl.pathname ===
      `/api/v1/facts/${REINTERPRETED_FACT_ID}/explanation`
    ) {
      await route.fulfill({ json: reinterpretedCitationChain });
      return;
    }
    await route.abort("blockedbyclient");
  });
  await page.route(`**/api/v1/**/content**`, async (route) => {
    const requestUrl = new URL(route.request().url());
    contentRequests.push(requestUrl.pathname);
    const reinterpretedContentPath =
      `/api/v1/facts/${REINTERPRETED_FACT_ID}/versions/2` +
      `/evidence/${RETAINED_EVIDENCE_ID}/content`;
    if (requestUrl.pathname === reinterpretedContentPath) {
      await route.fulfill({
        body: REINTERPRETED_DOCUMENT_TEXT,
        contentType: "text/plain; charset=utf-8",
      });
      return;
    }
    const createdContentPath =
      `/api/v1/facts/${CREATED_FACT_ID}/versions/1` +
      `/evidence/${CREATED_EVIDENCE_ID}/content`;
    if (requestUrl.pathname === createdContentPath) {
      await route.fulfill({
        body: DOCUMENT_TEXT,
        contentType: "text/plain; charset=utf-8",
      });
      return;
    }
    await route.abort("blockedbyclient");
  });

  await page.goto(historyUrl());

  const discoveredChange = page.getByRole("article", {
    name: `Created fact ${CREATED_FACT_ID} version 1`,
  });
  const reinterpretedChange = page.getByRole("article", {
    name: `Superseded fact ${REINTERPRETED_FACT_ID} from version 1 to version 2`,
  });

  try {
    await discoveredChange
      .getByRole("button", {
        name: `Open exact evidence ${CREATED_EVIDENCE_ID}`,
      })
      .click();
    await expect.poll(() => explanationRequests.length).toBe(1);

    await reinterpretedChange
      .getByRole("button", {
        name: `Open exact evidence ${RETAINED_EVIDENCE_ID}`,
      })
      .click();

    const activeDrawer = page.getByRole("dialog");
    await expect(activeDrawer).toHaveAccessibleName(
      `Evidence ${RETAINED_EVIDENCE_ID}`,
    );
    await expect(
      activeDrawer.getByRole("group", { name: "Accepted fact" }),
    ).toContainText(`${REINTERPRETED_FACT_ID} version 2`);
    await expect(
      activeDrawer.getByRole("group", { name: "Evidence" }),
    ).toContainText(RETAINED_EVIDENCE_ID);
    await expect(
      activeDrawer.getByRole("group", { name: "Document version" }),
    ).toContainText(REINTERPRETED_DOCUMENT_VERSION_ID);
    await expect(activeDrawer.getByRole("group", { name: "Source" })).toContainText(
      `Official Policy Register ${REINTERPRETED_SOURCE_ID}`,
    );
    await expect(activeDrawer.getByLabel("Retained document text")).toHaveText(
      REINTERPRETED_DOCUMENT_TEXT,
    );

    releaseCreatedExplanation();
    await expect.poll(() => createdExplanationFulfilled).toBe(true);
    await settleBrowserWork(page);

    await expect(activeDrawer).toHaveAccessibleName(
      `Evidence ${RETAINED_EVIDENCE_ID}`,
    );
    await expect(
      activeDrawer.getByRole("group", { name: "Accepted fact" }),
    ).toContainText(`${REINTERPRETED_FACT_ID} version 2`);
    await expect(
      activeDrawer.getByRole("group", { name: "Evidence" }),
    ).toContainText(RETAINED_EVIDENCE_ID);
    await expect(
      activeDrawer.getByRole("group", { name: "Document version" }),
    ).toContainText(REINTERPRETED_DOCUMENT_VERSION_ID);
    await expect(activeDrawer.getByRole("group", { name: "Source" })).toContainText(
      `Official Policy Register ${REINTERPRETED_SOURCE_ID}`,
    );
    await expect(activeDrawer.getByLabel("Retained document text")).toHaveText(
      REINTERPRETED_DOCUMENT_TEXT,
    );
    expect(contentRequests).toEqual([
      `/api/v1/facts/${REINTERPRETED_FACT_ID}/versions/2` +
        `/evidence/${RETAINED_EVIDENCE_ID}/content`,
    ]);
  } finally {
    releaseCreatedExplanation();
  }
});

test("t367_beh_038: closing while retained content is in flight keeps the drawer closed", async ({
  page,
}) => {
  const contentRequests: string[] = [];
  let releaseContent = (): void => {};
  let contentFulfilled = false;
  const contentGate = new Promise<void>((resolve) => {
    releaseContent = resolve;
  });

  await page.route(`**/api/v1/deltas/${ENTITY_ID}**`, async (route) =>
    route.fulfill({ json: deltaResult }),
  );
  await page.route(`**/api/v1/facts/**/explanation**`, async (route) =>
    route.fulfill({ json: citationChain }),
  );
  await page.route(`**/api/v1/**/content**`, async (route) => {
    contentRequests.push(route.request().url());
    await contentGate;
    await route.fulfill({
      body: DOCUMENT_TEXT,
      contentType: "text/plain; charset=utf-8",
    });
    contentFulfilled = true;
  });

  await page.goto(historyUrl());

  try {
    await page
      .getByRole("article", {
        name: `Created fact ${CREATED_FACT_ID} version 1`,
      })
      .getByRole("button", {
        name: `Open exact evidence ${CREATED_EVIDENCE_ID}`,
      })
      .click();
    await expect.poll(() => contentRequests.length).toBe(1);

    const drawer = page.getByRole("dialog", {
      name: `Evidence ${CREATED_EVIDENCE_ID}`,
    });
    await expect(drawer).toBeVisible();
    await drawer.getByRole("button", { name: /close/i }).click();
    await expect(drawer).toHaveCount(0);

    releaseContent();
    await expect.poll(() => contentFulfilled).toBe(true);
    await settleBrowserWork(page);

    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(page.getByRole("alert")).toHaveCount(0);
  } finally {
    releaseContent();
  }
});

test("t367_beh_038: a mismatched explanation is terminal without rendering its chain", async ({
  page,
}) => {
  const contentRequests: string[] = [];

  await page.route(`**/api/v1/deltas/${ENTITY_ID}**`, async (route) =>
    route.fulfill({ json: deltaResult }),
  );
  await page.route(`**/api/v1/facts/**/explanation**`, async (route) =>
    route.fulfill({ json: reinterpretedCitationChain }),
  );
  await page.route(`**/api/v1/**/content**`, async (route) => {
    contentRequests.push(route.request().url());
    await route.abort("blockedbyclient");
  });

  await page.goto(historyUrl());
  await page
    .getByRole("article", {
      name: `Created fact ${CREATED_FACT_ID} version 1`,
    })
    .getByRole("button", {
      name: `Open exact evidence ${CREATED_EVIDENCE_ID}`,
    })
    .click();

  const alert = page.getByRole("alert");
  await expect(alert).toBeVisible();
  await expect(alert).toContainText(CREATED_FACT_ID);
  await expect(alert).toContainText(/version\s+1/i);
  await expect(alert).toContainText(CREATED_EVIDENCE_ID);
  await expect(page.getByText(/loading/i)).toHaveCount(0);
  await expect(page.getByText(REINTERPRETED_DOCUMENT_VERSION_ID)).toHaveCount(0);
  await expect(page.getByText(REINTERPRETED_SOURCE_ID)).toHaveCount(0);
  await expect(page.getByText("Official Policy Register")).toHaveCount(0);
  expect(contentRequests).toEqual([]);
});

test("t367_beh_038: a terminal retained-content failure preserves the requested identity without loading", async ({
  page,
}) => {
  const contentRequests: string[] = [];

  await page.route(`**/api/v1/deltas/${ENTITY_ID}**`, async (route) =>
    route.fulfill({ json: deltaResult }),
  );
  await page.route(`**/api/v1/facts/**/explanation**`, async (route) =>
    route.fulfill({ json: citationChain }),
  );
  await page.route(`**/api/v1/**/content**`, async (route) => {
    contentRequests.push(route.request().url());
    await route.fulfill({
      status: 409,
      json: { detail: "Retained evidence binding no longer matches" },
    });
  });

  await page.goto(historyUrl());
  await page
    .getByRole("article", {
      name: `Created fact ${CREATED_FACT_ID} version 1`,
    })
    .getByRole("button", {
      name: `Open exact evidence ${CREATED_EVIDENCE_ID}`,
    })
    .click();

  const alert = page.getByRole("alert");
  await expect(alert).toBeVisible();
  await expect(alert).toContainText(CREATED_FACT_ID);
  await expect(alert).toContainText(/version\s+1/i);
  await expect(alert).toContainText(CREATED_EVIDENCE_ID);
  await expect(page.getByText(/loading/i)).toHaveCount(0);
  expect(contentRequests).toHaveLength(1);
  const contentRequest = new URL(contentRequests[0]);
  expect(contentRequest.pathname).toBe(
    `/api/v1/facts/${CREATED_FACT_ID}/versions/1` +
      `/evidence/${CREATED_EVIDENCE_ID}/content`,
  );
  expect(contentRequest.search).toBe("");
});

test("t369_beh_038: a browser-history transition atomically replaces query and provenance identity", async ({
  page,
}) => {
  const bEntityId = "23232323-2323-4323-8323-232323232323";
  const bFactId = "24242424-2424-4424-8424-242424242424";
  const bChangeId = "25252525-2525-4525-8525-252525252525";
  const bEvidenceId = "26262626-2626-4626-8626-262626262626";
  const bCheckedSourceId = "27272727-2727-4727-8727-272727272727";
  const bOverdueSourceId = "28282828-2828-4828-8828-282828282828";
  const bFrom = "2025-03-10T00:00:00Z";
  const bTo = "2025-03-11T00:00:00Z";
  const bEffectiveAt = "2025-03-10T06:00:00Z";
  const bDetectedAt = "2025-03-10T12:30:00Z";
  const bUnresolvedSubject = "ultimate-owner-of-southstar";
  const bUnresolvedReason = "Primary registry review remains outstanding";
  const bDeltaResult = {
    ...deltaResult,
    from: bFrom,
    to: bTo,
    temporal_view: "world",
    scope: {
      entity_refs: [bEntityId],
      predicate_ids: [],
      jurisdictions: [],
    },
    changes: [
      {
        ...deltaResult.changes[0],
        change_id: bChangeId,
        fact_after: {
          fact_id: bFactId,
          version_no: 1,
        },
        evidence_added: [bEvidenceId],
        citations: [
          {
            fact_id: bFactId,
            evidence_id: bEvidenceId,
          },
        ],
        detected_at: bDetectedAt,
        effective_at: bEffectiveAt,
      },
    ],
    coverage: {
      checked_source_ids: [bCheckedSourceId],
      overdue_source_ids: [bOverdueSourceId],
      unresolved: [
        {
          subject_ref: bUnresolvedSubject,
          reason: bUnresolvedReason,
        },
      ],
    },
  };
  const aExplanationRequests: string[] = [];
  const aContentRequests: string[] = [];
  const aRequestsStartedAfterTransition: string[] = [];
  const bDeltaRequests: string[] = [];
  let transitionedToB = false;
  let releaseRetriedAExplanation = (): void => {};
  let retriedAExplanationReleased = false;
  const retriedAExplanationGate = new Promise<void>((resolve) => {
    releaseRetriedAExplanation = resolve;
  });
  let releaseBDelta = (): void => {};
  const bDeltaGate = new Promise<void>((resolve) => {
    releaseBDelta = resolve;
  });

  await page.route(`**/api/v1/deltas/${ENTITY_ID}**`, async (route) => {
    const requestUrl = new URL(route.request().url());
    expect(requestUrl.pathname).toBe(`/api/v1/deltas/${ENTITY_ID}`);
    expect(Object.fromEntries(requestUrl.searchParams)).toEqual({
      from: FROM,
      to: TO,
      temporal_view: "belief",
    });
    await route.fulfill({ json: deltaResult });
  });
  await page.route(`**/api/v1/deltas/${bEntityId}**`, async (route) => {
    const requestUrl = new URL(route.request().url());
    bDeltaRequests.push(requestUrl.href);
    expect(requestUrl.pathname).toBe(`/api/v1/deltas/${bEntityId}`);
    expect(Object.fromEntries(requestUrl.searchParams)).toEqual({
      from: bFrom,
      to: bTo,
      temporal_view: "world",
    });
    await bDeltaGate;
    await route.fulfill({ json: bDeltaResult });
  });
  await page.route(`**/api/v1/facts/**/explanation**`, async (route) => {
    const requestUrl = new URL(route.request().url());
    aExplanationRequests.push(requestUrl.href);
    if (transitionedToB) {
      aRequestsStartedAfterTransition.push(requestUrl.href);
    }
    expect([...requestUrl.searchParams.entries()]).toEqual([
      ["version", requestUrl.pathname.includes(REINTERPRETED_FACT_ID) ? "2" : "1"],
    ]);
    if (
      requestUrl.pathname ===
      `/api/v1/facts/${CREATED_FACT_ID}/explanation`
    ) {
      await route.fulfill({ json: citationChain });
      return;
    }
    if (
      requestUrl.pathname ===
      `/api/v1/facts/${REINTERPRETED_FACT_ID}/explanation`
    ) {
      const reinterpretedAttempts = aExplanationRequests.filter(
        (href) =>
          new URL(href).pathname ===
          `/api/v1/facts/${REINTERPRETED_FACT_ID}/explanation`,
      ).length;
      if (reinterpretedAttempts === 1) {
        await route.fulfill({
          status: 503,
          json: { detail: "Retained evidence service unavailable" },
        });
        return;
      }
      await retriedAExplanationGate;
      retriedAExplanationReleased = true;
      await route.fulfill({ json: reinterpretedCitationChain }).catch(() => {});
      return;
    }
    await route.abort("blockedbyclient");
  });
  await page.route(`**/api/v1/**/content**`, async (route) => {
    const requestUrl = new URL(route.request().url());
    aContentRequests.push(requestUrl.href);
    if (transitionedToB) {
      aRequestsStartedAfterTransition.push(requestUrl.href);
    }
    const createdContentPath =
      `/api/v1/facts/${CREATED_FACT_ID}/versions/1` +
      `/evidence/${CREATED_EVIDENCE_ID}/content`;
    if (requestUrl.pathname === createdContentPath && requestUrl.search === "") {
      await route.fulfill({
        body: DOCUMENT_TEXT,
        contentType: "text/plain; charset=utf-8",
      });
      return;
    }
    await route.abort("blockedbyclient");
  });

  await page.goto(historyUrl());

  const aCreatedChange = page.getByRole("article", {
    name: `Created fact ${CREATED_FACT_ID} version 1`,
  });
  await aCreatedChange
    .getByRole("button", {
      name: `Open exact evidence ${CREATED_EVIDENCE_ID}`,
    })
    .click();

  const selectedAChain = page.getByRole("dialog", {
    name: `Evidence ${CREATED_EVIDENCE_ID}`,
  });
  await expect(selectedAChain).toBeVisible();
  await expect(
    selectedAChain.getByRole("group", { name: "Accepted fact" }),
  ).toContainText(`${CREATED_FACT_ID} version 1`);
  await expect(selectedAChain.getByLabel("Retained document text")).toHaveText(
    DOCUMENT_TEXT,
  );
  await selectedAChain.getByRole("button", { name: /close/i }).click();

  await page
    .getByRole("article", {
      name: `Superseded fact ${REINTERPRETED_FACT_ID} from version 1 to version 2`,
    })
    .getByRole("button", {
      name: `Open exact evidence ${RETAINED_EVIDENCE_ID}`,
    })
    .click();

  const retryAlert = page.getByRole("alert");
  await expect(retryAlert).toContainText(/evidence.+temporarily unavailable/i);
  await expect(retryAlert).toContainText(RETAINED_EVIDENCE_ID);
  await retryAlert.getByRole("button", { name: /retry|try again/i }).click();
  await expect
    .poll(
      () =>
        aExplanationRequests.filter(
          (href) =>
            new URL(href).pathname ===
            `/api/v1/facts/${REINTERPRETED_FACT_ID}/explanation`,
        ).length,
    )
    .toBe(2);

  const bQuery = new URLSearchParams({
    view: "delta",
    entity_ref: bEntityId,
    from: bFrom,
    to: bTo,
    temporal_view: "world",
  });

  try {
    transitionedToB = true;
    await page.evaluate((nextUrl) => {
      window.history.pushState({ query: "B" }, "", nextUrl);
      window.dispatchEvent(
        new PopStateEvent("popstate", { state: window.history.state }),
      );
    }, `/?${bQuery.toString()}`);

    await expect.poll(() => bDeltaRequests.length).toBe(1);

    const historyHeader = page
      .getByRole("heading", { name: "Change history", level: 1 })
      .locator("../..");
    await expect(historyHeader).toContainText(bEntityId);
    await expect(historyHeader).toContainText(bFrom);
    await expect(historyHeader).toContainText(bTo);
    expect(
      await page.evaluate(() =>
        Object.fromEntries(new URL(window.location.href).searchParams),
      ),
    ).toEqual({
      view: "delta",
      entity_ref: bEntityId,
      from: bFrom,
      to: bTo,
      temporal_view: "world",
    });
    await expect(page.getByRole("article")).toHaveCount(0);
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(page.getByRole("alert")).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: /retry|try again/i }),
    ).toHaveCount(0);

    releaseBDelta();

    const bChange = page.getByRole("article", {
      name: `Created fact ${bFactId} version 1`,
    });
    await expect(bChange).toBeVisible();
    await expect(bChange).toContainText(bEvidenceId);
    await expect(bChange).toContainText(`World effective time ${bEffectiveAt}`);
    await expect(bChange).toContainText(`Belief detection time ${bDetectedAt}`);
    await expect(
      page.getByRole("article", {
        name: `Created fact ${CREATED_FACT_ID} version 1`,
      }),
    ).toHaveCount(0);
    await expect(
      page.getByRole("article", {
        name: `Superseded fact ${REINTERPRETED_FACT_ID} from version 1 to version 2`,
      }),
    ).toHaveCount(0);

    const bCoverage = page.getByRole("region", { name: "Coverage" });
    await expect(bCoverage).toContainText(`Checked ${bCheckedSourceId}`);
    await expect(bCoverage).toContainText(`Overdue ${bOverdueSourceId}`);
    await expect(bCoverage).toContainText(
      `Unresolved ${bUnresolvedSubject}: ${bUnresolvedReason}`,
    );

    releaseRetriedAExplanation();
    await expect.poll(() => retriedAExplanationReleased).toBe(true);
    await settleBrowserWork(page);

    await expect(bChange).toBeVisible();
    await expect(bCoverage).toContainText(`Checked ${bCheckedSourceId}`);
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(page.getByRole("alert")).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: /retry|try again/i }),
    ).toHaveCount(0);
    await expect(page.getByText(CREATED_FACT_ID, { exact: false })).toHaveCount(0);
    await expect(
      page.getByText(REINTERPRETED_FACT_ID, { exact: false }),
    ).toHaveCount(0);
    expect(aRequestsStartedAfterTransition).toEqual([]);
    expect(aContentRequests).toHaveLength(1);
    expect(new URL(aContentRequests[0]).pathname).toBe(
      `/api/v1/facts/${CREATED_FACT_ID}/versions/1` +
        `/evidence/${CREATED_EVIDENCE_ID}/content`,
    );
  } finally {
    releaseBDelta();
    releaseRetriedAExplanation();
  }
});

test("BEH-038: no supported change is an explicit covered outcome", async ({
  page,
}) => {
  const noSupportedChangeResult = {
    ...deltaResult,
    outcome: "no_supported_change",
    changes: [],
  };

  await page.route(`**/api/v1/deltas/${ENTITY_ID}**`, async (route) =>
    route.fulfill({ json: noSupportedChangeResult }),
  );

  await page.goto(historyUrl());

  await expect(
    page.getByRole("heading", { name: "Change history", level: 1 }),
  ).toBeVisible();
  await expect(
    page.getByRole("status", { name: "No supported change" }),
  ).toContainText("No supported change was found for this interval");
  await expect(page.getByRole("article")).toHaveCount(0);
  await assertCoverage(page);
});
