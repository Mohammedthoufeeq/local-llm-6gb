// The same page with the real model. Checks facts, not wording. Uses a sample document.
const { test, expect } = require("@playwright/test");
const NAME = "harborline-red-team-report.txt";
const TEXT = `Harborline Logistics, internal red team exercise.

Finding 1, critical: the service account svc-backup is a member of Domain Admins and its password has not changed since 2019. Fix: remove svc-backup from Domain Admins and replace it with a group managed service account.

Finding 2, medium: LLMNR is enabled on all workstations. Fix: turn off LLMNR with a group policy.

Finding 3, low: three former employees still have active accounts. Fix: disable the accounts and review them every month.

The retest is planned for 14 February 2027. The contact during testing is the operations desk.`;
const say = async (page, t) => {
  await page.fill("#input", t); await page.press("#input", "Enter");
  await expect(page.locator("#sendBtn")).toHaveAttribute("title", "Send", { timeout: 120000 });
};
const last = (page) => page.locator(".msg.assistant").last();
const clean = async (request) => {
  for (const d of await (await request.get("/api/docs")).json()) if (d.name === NAME) await request.post("/api/docs/delete", { data: { id: d.id } });
};
test.beforeEach(async ({ page }) => { await page.goto("/"); await expect(page.locator("#statusDot")).toHaveClass(/ok/); });
test.afterEach(({ request }) => clean(request));

test("plain chat remembers the conversation", async ({ page }) => {
  await say(page, "My cat is called Biscuit. Reply with one short sentence.");
  await say(page, "What is my cat called?");
  await expect(last(page).locator(".content")).toContainText("Biscuit");
});

test("documents: right fact, real citation, follow-up, honest refusal", async ({ page }) => {
  await page.selectOption("#preset", "triage");
  await page.click("#docsBtn");
  await page.setInputFiles("#docFile", { name: NAME, mimeType: "text/plain", buffer: Buffer.from(TEXT) });
  await expect(page.locator("#docStatus")).toContainText("Ready");
  await page.click("#docsClose");
  await say(page, "What is the critical finding, and how do we fix it?");
  await expect(last(page).locator(".content")).toContainText("svc-backup");
  await last(page).locator(".cite").first().click();
  await expect(last(page).locator(".sources li.hit")).toContainText("Domain Admins");
  if (process.env.SHOTS) await page.screenshot({ path: "docs/img/pentest-report-chat.png" });
  await say(page, "And the medium finding?");
  await expect(last(page).locator(".content")).toContainText("LLMNR");
  await say(page, "What is the wifi password?");
  await expect(last(page).locator(".content")).toContainText(/do not say|could not find/i);
});

test("web: answers from a page and links to it", async ({ page }) => {
  await page.click("#webToggle");
  await say(page, "Who won the 2022 FIFA World Cup final?");
  await expect(last(page).locator(".content")).toContainText("Argentina");
  await expect(last(page).locator(".sources a").first()).toHaveAttribute("href", /^https:\/\//);
});
