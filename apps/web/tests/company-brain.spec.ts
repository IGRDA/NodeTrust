import { expect, test } from "playwright/test";

test("Company Brain has a team conversation and reuses a custom researcher", async ({
  page,
}) => {
  await page.goto("/research");
  await page.getByRole("group", { name: "Sources", exact: true }).getByRole("button", { name: "Web search", exact: true }).click();
  await page.getByText("Models & budget", { exact: true }).click();
  await page
    .getByLabel("Researcher instructions")
    .fill("Highlight conflicting ownership dates.");
  await page
    .getByRole("button", { name: "Save as default researcher" })
    .click();
  await page.goto("/brain");
  await expect(
    page.getByRole("heading", { name: "Team conversation" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Live activity" }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("link", { name: "Use independently" }),
  ).toHaveAttribute("href", "/research");
  await page.getByText("Configure the team", { exact: true }).click();
  await page.getByText("Models & budget", { exact: true }).click();
  await expect(page.getByLabel("Researcher instructions")).toHaveValue(
    "Highlight conflicting ownership dates.",
  );
  await expect(
    page.getByRole("group", { name: "Sources", exact: true }).getByRole("button", { name: "Web search", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByLabel("Coordinator model")).toBeVisible();
  await expect(page.getByLabel("Maximum research tasks")).toHaveValue("3");
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
});

test("Company Brain delegates a real research run and opens it in Research", async ({
  page,
}) => {
  test.skip(
    process.env.NODETRUST_LIVE_RESEARCH !== "1",
    "Requires the configured subscription models and admitted source",
  );
  test.setTimeout(180_000);
  await page.goto("/brain");
  const objective = "Verify Bloomberg Finance L.P.’s legal name and LEI registration status from the supplied GLEIF record. Cite the exact fields.";
  await page.getByLabel("Investigation objective").fill(objective);
  await page.getByText("Configure the team", { exact: true }).click();
  await page.getByLabel("Coordinator model").selectOption("codex");
  await page.getByLabel("Maximum research tasks").fill("1");
  await page.getByRole("group", { name: "Sources", exact: true }).getByRole("button", { name: "URLs", exact: true }).click();
  await page
    .getByLabel("Source URLs · one per line")
    .fill("https://api.gleif.org/api/v1/lei-records/5493001KJTIIGC8Y1R12");
  await page.getByText("Models & budget", { exact: true }).click();
  await page
    .getByRole("combobox", { name: "Research model", exact: true })
    .selectOption("codex");
  await page.getByLabel("Independent judge").selectOption("claude");
  await page.getByLabel("Time limit (seconds)").fill("120");
  await page.getByLabel("Document limit").fill("1");
  await page.getByRole("button", { name: "Start investigation" }).click();
  await expect(page).toHaveURL(/\/brain\?run=/);
  const sidebar = await page.locator(".brain-sidebar").boundingBox();
  const team = await page.locator(".brain-team").boundingBox();
  expect(team!.width).toBeLessThanOrEqual(sidebar!.width);
  const brainUrl = page.url();
  const brainId = new URL(brainUrl).searchParams.get("run");
  await expect(
    page.getByRole("link", { name: "Open delegated research" }),
  ).toBeVisible({ timeout: 60_000 });
  await expect(
    page.getByRole("button", { name: "Send follow-up" }),
  ).toBeEnabled({ timeout: 120_000 });
  await expect(page.locator(".brain-messages")).toContainText(
    "Research returned to Company Brain.",
  );
  await page.locator(".research-deliverable > summary").click();
  await expect(page.locator(".research-deliverable")).toContainText(
    "Bloomberg Finance L.P.",
  );
  await page.getByRole("link", { name: "Open full research activity" }).click();
  await expect(
    page.getByRole("heading", { name: "Research studio" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Findings" }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Open Company Brain investigation" }),
  ).toHaveAttribute("href", `/brain?run=${brainId}`);
  await expect(page.locator(".run-history")).not.toContainText(objective);
  await page
    .getByRole("link", { name: "Open Company Brain investigation" })
    .click();
  await expect(page).toHaveURL(brainUrl);
  await expect(page.locator(".brain-messages")).toContainText(objective);
  const completed = await page.request.get(`/api/v1/workbench/runs/${brainId}`);
  expect((await completed.json()).status).toBe("completed");
  const response = await page.request.post("/api/v1/workbench/evaluations", {
    data: { run_ids: [brainId], suite: "brain", judge: false },
  });
  expect(response.ok()).toBeTruthy();
  const evaluation = await response.json();
  expect(evaluation.results[0].checks.delegation_links_resolve).toBe(true);
  expect(evaluation.results[0].checks.delegated_research_checks).toBe(true);
});
