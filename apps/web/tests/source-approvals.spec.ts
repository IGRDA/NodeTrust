import { expect, test } from "playwright/test";
import type { SourcePolicyEntry } from "../../../packages/contracts-codegen/generated/typescript/index";

for (const denied of [false, true]) {
  test(`custom source approval ${denied ? "refuses denied policy" : "persists and revokes"}`, async ({ page }) => {
    const maintained: SourcePolicyEntry = { policy_id: "configured:www.sec.gov", domain: "www.sec.gov", origin: "built_in", status: "active", source_id: "sec", terms_url: "https://www.sec.gov/terms", request: null, reviewed_at: null, revoked_at: null, revoked_by: null, revocation_reason: null };
    let entries = [maintained];
    let approvals = 0;
    await page.route("**/api/v1/predicates", (route) => route.fulfill({ json: { predicates: [{ predicate_id: "OFFICER_OF", display_label: "Officer of" }] } }));
    await page.route("**/api/v1/workbench/sources**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON();
        if (path.endsWith("/revoke")) {
          expect(body).toEqual({ reviewer: "Test reviewer", reason: "Permission withdrawn" });
          entries = entries.map((entry) => entry.origin === "custom" ? { ...entry, status: "revoked", revoked_at: "2026-09-19T18:00:00Z", revoked_by: body.reviewer, revocation_reason: body.reason } : entry);
          await route.fulfill({ json: entries[1] }); return;
        }
        approvals++;
        expect(body.confirmed).toBe(true);
        expect(body.original_publication_confirmed).toBe(true);
        expect(body.predicates).toEqual(["OFFICER_OF"]);
        expect(body.retention).toBe("project_lifetime");
        if (denied) { await route.fulfill({ status: 409, json: { detail: "The website’s robots policy disallows retrieval" } }); return; }
        const entry: SourcePolicyEntry = { policy_id: "approval-1", domain: body.domain, origin: "custom", status: "active", source_id: "source-1", terms_url: body.terms_url, request: body, reviewed_at: "2026-09-19T17:00:00Z", revoked_at: null, revoked_by: null, revocation_reason: null };
        entries.push(entry); await route.fulfill({ json: entry }); return;
      }
      await route.fulfill({ json: entries });
    });
    await page.goto("/settings/sources");
    await expect(page.getByText("Built-in", { exact: true })).toBeVisible();
    await page.getByLabel("Website domain").fill("publisher.example");
    await page.getByRole("button", { name: "Approve source…", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Approve source" });
    await expect(dialog.getByLabel("Terms or permission URL")).toHaveValue("https://publisher.example/");
    await expect(dialog.getByLabel("Reviewed by")).toHaveValue("Local workspace operator");
    await expect(dialog.getByLabel("Permission basis")).toHaveValue(/publisher.example/);
    await expect(dialog.getByLabel("Relationships this source may support")).toHaveValues(["OFFICER_OF"]);
    await expect(dialog.getByRole("checkbox").nth(0)).toBeChecked();
    await expect(dialog.getByRole("checkbox").nth(1)).toBeChecked();
    expect(approvals).toBe(0);
    await dialog.getByLabel("Terms or permission URL").fill("https://publisher.example/terms");
    await dialog.getByLabel("Permission basis").fill("Written permission for this project");
    await dialog.getByLabel("Reviewed by").fill("Test reviewer");
    await dialog.getByLabel("Relationships this source may support").selectOption("OFFICER_OF");
    await dialog.getByRole("button", { name: "Accept approval" }).click();
    if (denied) {
      await expect(dialog.getByRole("alert")).toContainText("robots policy disallows");
      expect(entries).toEqual([maintained]);
      return;
    }
    await expect(dialog).toHaveCount(0);
    await expect(page.getByRole("status")).toContainText("Refresh evidence");
    await page.reload();
    await expect(page.getByText("Custom", { exact: true })).toBeVisible();
    await page.getByText("Custom approval · active", { exact: true }).click();
    await expect(page.getByText("Written permission for this project", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Revoke approval", exact: true }).click();
    await page.getByLabel("Revoked by").fill("Test reviewer");
    await page.getByLabel("Reason", { exact: true }).fill("Permission withdrawn");
    await page.getByRole("button", { name: "Confirm revocation" }).click();
    await expect(page.getByText("Custom approval · revoked", { exact: true })).toBeVisible();
    expect(entries[0]).toEqual(maintained);
  });
}
