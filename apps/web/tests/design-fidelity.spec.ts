import { readFile } from "node:fs/promises";
import { expect, test } from "playwright/test";
import { workspaceApi } from "./fixtures/workspaceApi";
import { openExportMenu } from "./fixtures/popovers";

async function place(page: import("playwright/test").Page) {
  await page.getByLabel("Search companies, people and addresses").fill("Uralmet");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await page.getByRole("button", { name: "Add Uralmet Mining & Metallurgical Combine JSC to the canvas", exact: true }).click();
  await expect(page.locator(".canvas-bar")).toContainText(/[1-9]\d* nodes?/);
}

test.beforeEach(async ({ page }) => {
  await workspaceApi(page);
  await page.goto("/");
});

for (const width of [1200, 1024, 390]) {
  test(`the inspector remains usable and dismissible at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await place(page);
    const inspector = page.getByRole("complementary", { name: "Inspector", exact: true });
    await expect(inspector).toBeVisible();
    await expect(inspector.getByRole("heading", { name: "Uralmet Mining & Metallurgical Combine JSC", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Close inspector", exact: true }).click();
    await expect(inspector).toBeHidden();
    await expect(page.getByTestId("graph-canvas")).toBeVisible();
  });
}

test("PNG exports the rendered graph as a valid image", async ({ page }) => {
  await place(page);
  await openExportMenu(page);
  const downloaded = page.waitForEvent("download");
  await page.getByTestId("export-png").click();
  const download = await downloaded;
  expect(download.suggestedFilename()).toBe("nodetrust-graph.png");
  const bytes = await readFile((await download.path())!);
  expect(bytes.subarray(0, 8)).toEqual(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]));
  expect(bytes.readUInt32BE(16)).toBeGreaterThan(100);
  expect(bytes.readUInt32BE(20)).toBeGreaterThan(100);
});

test("JSON exports refs, selection, clocks and policy without cached facts", async ({ page }) => {
  await place(page);
  await openExportMenu(page);
  const downloaded = page.waitForEvent("download");
  await page.getByTestId("export-json").click();
  const download = await downloaded;
  const data = JSON.parse(await readFile((await download.path())!, "utf8"));
  expect(data.schema).toBe(3);
  const item = data.investigations[0];
  expect(item.node_refs.length).toBeGreaterThan(1);
  expect(item.node_refs).toContain(item.selected_ref);
  expect(new Date(item.world_at).toString()).not.toBe("Invalid Date");
  expect(new Date(item.belief_at).toString()).not.toBe("Invalid Date");
  expect(item.policy_revision).toBe(1);
  expect(Object.keys(item).sort()).toEqual(["id", "name", "mode", "node_refs", "selected_ref", "filters", "world_at", "belief_at", "citation_chain_ids", "saved_at", "policy_revision"].sort());
  expect(JSON.stringify(data)).not.toContain("Uralmet");
});

test("a new empty investigation clears the working set and keeps saved bookmarks", async ({ page }) => {
  await place(page);
  await page.getByLabel("Investigation name").fill("Keep this investigation");
  await page.getByTestId("investigation-save").click();
  await expect(page.getByTestId("investigation-count")).toHaveText("1");
  await page.getByTestId("investigation-list-toggle").click();
  await page.getByRole("button", { name: "+ New empty investigation", exact: true }).click();
  await expect(page.getByTestId("canvas-empty")).toBeVisible();
  await expect(page.getByLabel("Investigation name")).toHaveValue("");
  await expect(page.getByTestId("investigation-count")).toHaveText("1");
});

test("the search rail marks entities already on the graph", async ({ page }) => {
  await place(page);
  await expect(page.getByRole("button", { name: "Select Uralmet Mining & Metallurgical Combine JSC on the canvas", exact: true })).toHaveText("✓");
});

test("the report embeds the current graph alongside facts and citations", async ({ page }) => {
  await place(page);
  await openExportMenu(page);
  const downloaded = page.waitForEvent("download");
  await page.getByTestId("export-html").click();
  const html = await readFile((await (await downloaded).path())!, "utf8");
  expect(html).toContain('alt="Current investigation graph"');
  expect(html).toContain('src="data:image/png;base64,');
  expect(html).toMatch(/<h2>Citations \([1-9]\d*\)<\/h2>/);
});

test("relationship evidence includes the accepted fact chain and exact Unicode span", async ({ page }) => {
  const { propertiesFor, REFS } = await import("./fixtures/workspace");
  const record = propertiesFor(REFS.uralmet);
  const connection = record.connection_groups![0]!.connections[0]!;
  const evidenceId = connection.evidence_ids[0]!;
  const quote = "Retained accepted statement.";
  const document = `😀 ${quote} After the cited passage.`;
  const chain = {
    schema_version: "1.0.0", as_of: "2026-09-26T00:00:00Z", belief_as_of: "2026-09-26T00:00:00Z",
    citation_chain_id: "chain-test", chain_digest: "a".repeat(64),
    assertion: { assertion_id: "assertion-test", fact_id: connection.fact_id, fact_version_no: connection.version_no, rendering: "plain", text: "Evidence-backed relationship" },
    fact: { fact_id: connection.fact_id, version_no: connection.version_no, decision_id: "decision-test", run_id: "run-test", evidence_ids: [evidenceId], recorded_from: "2026-09-25T00:00:00Z", recorded_to: null, valid_from: null, valid_to: null, date_unknown_reason: "Unknown" },
    claim: { claim_id: "claim-test", evidence_ids: [evidenceId], run_id: "run-test", semantic_digest: "b".repeat(64) },
    decision: { claim_id: "claim-test", decision_id: "decision-test", disposition: "accept", decided_at: "2026-09-25T00:00:00Z", fact_id: connection.fact_id, fact_version_no: connection.version_no, run_id: "run-test" },
    evidence_spans: [{ evidence_id: evidenceId, document_version_id: "document-test", start_offset: 2, end_offset: 2 + Array.from(quote).length, quoted_text: quote, offset_coordinate_system: "unicode_code_point", offset_interval: "half_open", content_trust: "untrusted_source_text", verdict: "entailed" }],
    document_versions: [{ document_version_id: "document-test", source_id: "source-test", blob_ref: "retained-test", content_digest: "c".repeat(64), fetched_at: "2026-09-25T00:00:00Z", published_at: null, published_at_unknown_reason: "Unknown" }],
    sources: [{ source_id: "source-test", name: "Retained test source", source_key: "test", source_version: 1, producer_use: "evidence" }],
    run: { run_id: "run-test", state: "completed", config_hash: "d".repeat(64), run_envelope_digest: "e".repeat(64), world_clock_as_of: "2026-09-26T00:00:00Z" },
  } satisfies import("../../../packages/contracts-codegen/generated/typescript/index").CitationChain;
  await page.route(`**/api/v1/facts/${connection.fact_id}/explanation?*`, async route => {
    expect(new URL(route.request().url()).searchParams.get("version")).toBe(String(connection.version_no));
    await route.fulfill({ json: chain });
  });
  await page.route(`**/api/v1/facts/${connection.fact_id}/versions/${connection.version_no}/evidence/${evidenceId}/content`, route => route.fulfill({ contentType: "text/plain", body: document }));
  await place(page);
  await page.getByRole("tab", { name: /Connections/ }).click();
  await page.locator(".connection-group .evidence-link").first().click();
  const drawer = page.getByRole("dialog", { name: "Evidence for Evidence-backed relationship", exact: true });
  await expect(drawer.getByRole("group", { name: "Accepted fact", exact: true })).toContainText(connection.fact_id);
  await expect(drawer.getByRole("group", { name: "Decision", exact: true })).toContainText("decision-test accept");
  await expect(drawer.getByRole("group", { name: "Claim", exact: true })).toContainText("claim-test");
  await expect(drawer.getByRole("group", { name: "Document version", exact: true })).toContainText("document-test");
  await expect(drawer.locator("mark")).toHaveText(quote);
  await expect(drawer.getByLabel("Retained document text")).toHaveText(document);
  await drawer.getByRole("button", { name: "Close evidence", exact: true }).click();
  await expect(drawer).toBeHidden();
});

test("an unavailable fact chain keeps the retained relationship evidence accessible", async ({ page }) => {
  await place(page);
  await page.getByRole("tab", { name: /Connections/ }).click();
  await page.locator(".connection-group .evidence-link").first().click();
  const drawer = page.getByRole("dialog", { name: "Evidence for graph edge", exact: true });
  await expect(drawer.getByRole("alert")).toContainText("The full citation chain could not be loaded");
  await expect(drawer.locator("mark")).not.toBeEmpty();
  await drawer.getByRole("button", { name: "Close evidence", exact: true }).click();
  await expect(drawer).toBeHidden();
});
