import { expect, test } from "playwright/test";

test("public company leadership produces a cited preview and a guarded knowledge proposal", async ({
  page,
}) => {
  test.skip(
    process.env.NODETRUST_LIVE_RESEARCH !== "1",
    "Requires live web and configured subscription models",
  );
  test.setTimeout(240_000);
  const parent = process.env.NODETRUST_RESEARCH_RETRY_RUN;
  await page.goto(parent ? `/research?run=${parent}` : "/research");
  await page
    .getByRole("textbox", { name: /research question/i })
    .fill(
      "Who is the current president of The Coca-Cola Company, and who is its CEO? Distinguish the two roles using the company's current official leadership page.",
    );
  await page.getByRole("group", { name: "Sources", exact: true }).getByRole("button", { name: "Web search", exact: true }).click();
  await page
    .getByLabel("Researcher instructions")
    .fill(
      "Prefer the official company leadership page. Distinguish current roles from former and announced appointments. State unknown dates.",
    );
  await page.getByText("Models & budget", { exact: true }).click();
  await page
    .getByRole("combobox", { name: "Research model", exact: true })
    .selectOption("codex");
  await page.getByLabel("Document limit").fill("3");
  await page.getByLabel("Time limit (seconds)").fill("180");
  await page
    .getByRole("button", { name: parent ? "Ask follow-up" : "Start research" })
    .click();
  await expect(page.locator(".research-answer")).toContainText("John Murphy", {
    timeout: 180_000,
  });
  await expect(page.locator(".research-answer")).toContainText(
    "Henrique Braun",
  );
  await expect(page.locator(".research-answer a").first()).toHaveAttribute(
    "href",
    /coca-colacompany\.com/,
  );
  const proposal = page.locator(".knowledge-proposal");
  await expect(
    proposal.getByRole("heading", {
      name: "Add these findings to company knowledge?",
    }),
  ).toBeVisible();
  await expect(proposal.getByRole("button", { name: "Add to database", exact: true })).toBeEnabled();
  await expect(proposal).toContainText("Prepare → Review → Confirm");
  await expect(proposal.getByRole("button", { name: "Confirm database changes", exact: true })).toHaveCount(0);
  await page.reload();
  await expect(page.locator(".research-answer")).toContainText("John Murphy");
  await expect(page.locator(".knowledge-proposal")).toBeVisible();
  console.log(`Verified corrected research: ${page.url()}`);
});
