import { readFile } from "node:fs/promises";
import { expect, test } from "playwright/test";
import { workspaceApi } from "./fixtures/workspaceApi";
import { REFS, propertiesFor } from "./fixtures/workspace";
import { openExportMenu } from "./fixtures/popovers";

test.beforeEach(async ({ page }) => { await workspaceApi(page); });

async function selectCompany(page: import("playwright/test").Page) {
  await page.goto("/");
  await page.getByLabel("Search companies, people and addresses").fill("uralmet");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await page.locator(".rail-result").first().click();
}

test("country policy colors stay separate from direct and indirect evidence", async ({ page }) => {
  await page.route("**/intelligence?**", route => route.fulfill({ json: {
    entity_ref: REFS.uralmet, policy_revision: 1, path_depth: 2, coverage_notice: "Indirect connections do not transfer risk.",
    signals: [
      { country_code: "CN", level: "yellow", reason: "User policy", basis: "headquarters", connection: "direct", via_entity_ref: REFS.uralmet, fact_ids: [], evidence_ids: ["f0000000-0000-4000-8000-000000000001"] },
      { country_code: "RU", level: "red", reason: "User policy", basis: "incorporation", connection: "indirect", via_entity_ref: REFS.severstal, fact_ids: ["a0000000-0000-4000-8000-000000000001"], evidence_ids: ["f0000000-0000-4000-8000-000000000001"] },
    ],
  } }));
  await selectCompany(page);
  await page.getByRole("tab", { name: "Sanctions & risk" }).click();
  const panel = page.getByRole("region", { name: "Country connections" });
  await expect(panel.locator(".risk-signal.yellow")).toContainText("CN · Elevated");
  await expect(panel.locator(".risk-signal.red")).toContainText("RU · High");
  await expect(panel).toContainText("direct · headquarters");
  await expect(panel).toContainText("indirect · incorporation");
  await panel.getByText("RU · High").click();
  await expect(panel.getByRole("button", { name: "Evidence 1" })).toBeVisible();
  await expect(panel).toContainText("no country rating is a sanctions finding");
});

test("country policy saves a new revision and reports concurrent changes", async ({ page }) => {
  let revision = 1;
  await page.route("**/country-risk-policy", async route => {
    if (route.request().method() === "PUT") {
      const payload = route.request().postDataJSON();
      expect(payload.revision).toBe(revision);
      expect(payload.ratings[0].country_code).toBe("CN");
      if (revision === 2) return route.fulfill({ status: 409, json: { detail: "Conflict" } });
      revision += 1;
      return route.fulfill({ json: { ...payload, revision } });
    }
    return route.fallback();
  });
  await page.goto("/");
  await page.getByText("Country policy · v1", { exact: true }).click();
  await page.getByRole("button", { name: "Edit policy…", exact: true }).click();
  await page.getByLabel("Country rating 1").selectOption("red");
  await page.getByRole("button", { name: "Save new revision" }).click();
  await expect(page.locator(".country-policy summary")).toContainText("v2");
  await page.getByRole("button", { name: "Save new revision" }).click();
  await expect(page.getByRole("alert")).toContainText("Policy changed");
});

test("official proceedings retain appeal status and monetary details", async ({ page }) => {
  const record = propertiesFor(REFS.uralmet);
  const base = record.connection_groups![0]!.connections[0]!;
  await page.route("**/properties?**", route => route.fulfill({ json: { ...record, connection_groups: [{ category: "Activities", count: 1, connections: [{ ...base, predicate: "FINED_BY", predicate_label: "Fined by", carries_share: false, qualifiers: { authority: "Official regulator", case_reference: "CASE-2026-1", amount: 1250000, currency: "EUR", enforcement_status: "appealed" } }] }] } }));
  await selectCompany(page);
  await page.getByRole("tab", { name: "Sanctions & risk" }).click();
  await expect(page.locator(".enforcement-record")).toContainText("Proceeding status: appealed");
  await expect(page.locator(".enforcement-record")).toContainText("Amount: 1250000");
  await expect(page.locator(".enforcement-record")).toContainText("Currency: EUR");
  await expect(page.getByRole("tabpanel")).toContainText("not a complete screening");
});

test("people have icons and identity-aware research links", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Search companies, people and addresses").fill("volkov");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await page.locator(".rail-result").first().click();
  await expect(page.locator(".inspector-header .node-icon")).toBeVisible();
  await page.getByRole("link", { name: "Research this person" }).click();
  await expect(page.getByLabel("Research target")).toHaveValue("Person");
  await expect(page.getByLabel("identity", { exact: true })).toBeChecked();
  await expect(page.getByRole("textbox", { name: "Research question", exact: true })).toHaveValue(/VOLKOV/);
});

test("live schema-2 bookmarks retain identity and clocks and save with policy revision", async ({ page }) => {
  await page.addInitScript(ref => localStorage.setItem("nodetrust.workspace.investigations", JSON.stringify({ schema: 2, investigations: [{ id: "saved-id", name: "Retained investigation", mode: "live", node_refs: [ref], selected_ref: ref, filters: { kind: "Company" }, world_at: "2026-09-01T00:00:00Z", belief_at: "2026-09-02T00:00:00Z", citation_chain_ids: ["citation"], saved_at: "2026-09-03T00:00:00Z" }] })), REFS.uralmet);
  await page.goto("/");
  await page.getByTestId("investigation-list-toggle").click();
  const request = page.waitForRequest(r => r.url().includes("/neighborhood/") && r.url().includes("world_as_of=2026-09-01"));
  await page.getByTestId("investigation-open").click();
  expect(new URL((await request).url()).searchParams.get("belief_as_of")).toBe("2026-09-02T00:00:00Z");
  await expect(page.locator(".canvas-bar")).toContainText("1 node");
  await page.getByTestId("investigation-name").fill("Retained investigation");
  await page.getByTestId("investigation-save").click();
  const saved = await page.evaluate(() => JSON.parse(localStorage.getItem("nodetrust.workspace.investigations")!));
  expect(saved.schema).toBe(3);
  expect(saved.investigations[0].id).toBe("saved-id");
  expect(saved.investigations[0].policy_revision).toBe(1);
  expect(saved.investigations[0].filters).toEqual({ kind: "Company" });
  expect(saved.investigations[0].citation_chain_ids).toEqual(["citation"]);
});

test("export includes policy revision and evidence-backed qualifier columns", async ({ page }) => {
  await selectCompany(page);
  await page.locator(".rail-add").first().click();
  const download = page.waitForEvent("download");
  await openExportMenu(page);
  await page.getByTestId("export-csv").click();
  const path = await (await download).path();
  const body = await readFile(path!, "utf8");
  expect(body).toContain("Country policy revision: 1");
  expect(body).toContain('"evidence_id","details"');
  expect(body).not.toContain("DEMO DATA");
});
