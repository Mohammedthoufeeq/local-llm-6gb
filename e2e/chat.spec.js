const { test, expect } = require("@playwright/test");
const HANDBOOK = { name: "handbook.txt", mimeType: "text/plain",
  buffer: Buffer.from("Refund policy. Refunds are free for 30 days. Late refunds cost 5 euros.\n\nOpening hours are 10 to 18.") };
const model = async (request) => (await request.get("http://127.0.0.1:8981/")).json();
let errors;

test.beforeEach(async ({ page, request }) => {
  errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error" && !/status of (4|5)\d\d/.test(m.text())) errors.push(m.text()); });
  for (const d of await (await request.get("/api/docs")).json()) await request.post("/api/docs/delete", { data: { id: d.id } });
  await page.goto("/");
  await expect(page.locator("#statusText")).toHaveText("Fake 3B · 16K");
});
test.afterEach(() => expect(errors).toEqual([]));

const say = async (page, text) => { await page.fill("#input", text); await page.press("#input", "Enter"); };
const done = (page) => expect(page.locator("#sendBtn")).toHaveAttribute("title", "Send");
const answer = (page) => page.locator(".msg.assistant").last();
async function upload(page, file = HANDBOOK) {
  await page.click("#docsBtn");
  await page.setInputFiles("#docFile", file);
  await expect(page.locator("#docStatus")).toContainText("Ready");
  await page.click("#docsClose");
}

test("send, stream, and keep the chat after a reload", async ({ page }) => {
  await say(page, "hello there");
  await done(page);
  await expect(answer(page).locator(".content")).toHaveText("Echo: hello there");
  await expect(answer(page)).toContainText("50 tok/s");
  await page.reload();
  await page.getByRole("button", { name: "hello there", exact: true }).click();
  await expect(page.locator(".msg")).toHaveCount(2);
});

test("Shift+Enter makes a new line, empty messages are not sent", async ({ page }) => {
  await page.press("#input", "Enter");
  await expect(page.locator(".msg")).toHaveCount(0);
  await page.type("#input", "a"); await page.press("#input", "Shift+Enter"); await page.type("#input", "b");
  await expect(page.locator("#input")).toHaveValue("a\nb");
});

test("markdown renders and model output cannot run code", async ({ page }) => {
  await say(page, "markdown please");
  await done(page);
  const c = answer(page).locator(".content");
  await expect(c.locator("ol > li")).toHaveCount(2);
  await expect(c.locator("ol")).toHaveCount(1);
  await expect(c.locator("pre code")).toHaveText('class A:  # note\n    x = "class 1"');
  await expect(c.locator("td strong")).toHaveText("2");
  await expect(c.locator("img, a")).toHaveCount(0);
  expect(await page.evaluate(() => window.pwned)).toBeUndefined();
});

test("Stop ends the reply, reaches the model, and the chat still works", async ({ page, request }) => {
  const before = (await model(request)).aborted;
  await say(page, "slow story");
  await expect(answer(page).locator(".content")).toContainText("word3");
  await page.click("#sendBtn");
  await done(page);
  await expect(answer(page).locator(".note")).toHaveText("Stopped.");
  await expect.poll(async () => (await model(request)).aborted).toBeGreaterThan(before);
  await say(page, "next"); await done(page);
  await expect(answer(page).locator(".content")).toHaveText("Echo: next");
});

test("switching chats while a reply streams keeps both chats intact", async ({ page }) => {
  await say(page, "slow one");
  await expect(answer(page).locator(".content")).toContainText("word2");
  await page.click("#newChat");
  await expect(page.locator(".msg")).toHaveCount(0);
  await page.getByRole("button", { name: "● slow one", exact: true }).click();
  await expect(answer(page).locator(".content")).toContainText("word20");
  await page.click("#sendBtn"); await done(page);
  await expect(page.locator(".msg")).toHaveCount(2);
});

test("deleting the chat that is streaming stops it", async ({ page }) => {
  page.on("dialog", (d) => d.accept());
  await say(page, "slow two");
  await expect(answer(page).locator(".content")).toContainText("word1");
  await page.locator(".chat-item", { hasText: "slow two" }).hover();
  await page.getByLabel("Delete chat slow two").click();
  await done(page);
  await expect(page.getByText("slow two")).toHaveCount(0);
});

test("errors are readable, can be retried, and never go back to the model", async ({ page, request }) => {
  await say(page, "server error now"); await done(page);
  await expect(answer(page).locator(".note")).toHaveText("context size exceeded");
  await expect(page.getByRole("button", { name: "try again" })).toBeVisible();
  await say(page, "second"); await done(page);
  const sent = (await model(request)).requests.at(-1);
  expect(sent.map((m) => m.role)).toEqual(["system", "user"]);
  expect(JSON.stringify(sent)).not.toContain("context size exceeded");
});

test("a dropped connection is reported, not shown as a finished reply", async ({ page }) => {
  await say(page, "drop connection"); await done(page);
  await expect(answer(page).locator(".note.bad")).toBeVisible();
});

test("the length limit is explained", async ({ page }) => {
  await say(page, "too long"); await done(page);
  await expect(answer(page).locator(".note")).toContainText("length limit");
});

test("reasoning is folded away and not sent back", async ({ page, request }) => {
  await say(page, "think first"); await done(page);
  await expect(answer(page).locator(".content")).toHaveText("visible answer");
  await answer(page).locator(".reasoning summary").click();
  await expect(answer(page).locator(".r-body")).toHaveText("secret plan");
  await say(page, "again"); await done(page);
  expect(JSON.stringify((await model(request)).requests.at(-1))).not.toContain("secret plan");
});

test("edit and regenerate replace the last turn", async ({ page }) => {
  await say(page, "first try"); await done(page);
  await page.getByRole("button", { name: "regenerate" }).click(); await done(page);
  await expect(page.locator(".msg")).toHaveCount(2);
  await page.locator(".msg.user").hover();
  await page.getByRole("button", { name: "edit", exact: true }).click();
  await expect(page.locator("#input")).toHaveValue("first try");
  await say(page, "better"); await done(page);
  await expect(page.locator(".msg")).toHaveCount(2);
  await expect(answer(page).locator(".content")).toHaveText("Echo: better");
});

test("documents: upload, cited answer, open the source, remove", async ({ page }) => {
  await upload(page);
  await expect(page.locator("#docsToggle")).toHaveAttribute("aria-pressed", "true");
  await say(page, "What is the refund policy?"); await done(page);
  await expect(answer(page).locator(".content")).toContainText("free for 30 days");
  await expect(answer(page).locator(".warning")).toBeHidden();
  await answer(page).locator(".cite").click();
  await expect(answer(page).locator(".sources li.hit")).toContainText("Late refunds cost 5 euros");
  await page.click("#docsBtn");
  await page.getByLabel("Remove handbook.txt").click();
  await expect(page.locator("#docList li")).toHaveCount(0);
  await expect(page.locator("#docsToggle")).toHaveAttribute("aria-pressed", "false");
});

test("an invented number is corrected before it reaches the user", async ({ page }) => {
  await upload(page);
  await say(page, "What does a late refund cost? fixable"); await done(page);
  await expect(answer(page).locator(".content")).toContainText("5 euros");
  await expect(answer(page).locator(".content")).not.toContainText("999");
  await expect(answer(page).locator(".warning")).toBeHidden();
});

test("an invented number that survives the retry is flagged", async ({ page }) => {
  await upload(page);
  await say(page, "What does a late refund cost? stubborn"); await done(page);
  await expect(answer(page).locator(".warning")).toContainText("not in the sources: 777");
});

test("a question the documents do not cover gets no invented answer", async ({ page, request }) => {
  const filler = Array.from({ length: 40 }, (_, i) => `Section ${i}. The refund policy covers shipment number ${i} and nothing else at all, as agreed with the supplier in the yearly contract about refunds and shipments.`).join("\n\n");
  await upload(page, { ...HANDBOOK, name: "long.txt", buffer: Buffer.from(filler) });
  const n = (await model(request)).requests.length;
  await say(page, "Quantum chromodynamics lagrangian?"); await done(page);
  await expect(answer(page).locator(".content")).toContainText("could not find anything");
  expect((await model(request)).requests.length).toBe(n);
});

test("unsupported and empty files are refused with a reason", async ({ page }) => {
  await page.click("#docsBtn");
  await page.setInputFiles("#docFile", { name: "a.exe", mimeType: "x/y", buffer: Buffer.from("MZ") });
  await expect(page.locator("#docStatus")).toContainText("not supported");
  await page.setInputFiles("#docFile", { name: "b.txt", mimeType: "text/plain", buffer: Buffer.from("hi") });
  await expect(page.locator("#docStatus")).toContainText("No readable text");
});

test("web search: off by default, cites a link when on", async ({ page }) => {
  await expect(page.locator("#webToggle")).toHaveAttribute("aria-pressed", "false");
  await page.click("#webToggle");
  await say(page, "What is the refund policy?"); await done(page);
  await answer(page).locator(".cite").click();
  await expect(answer(page).locator(".sources a")).toHaveAttribute("href", "https://shop.example/refunds");
});

test("the API key never reaches the browser and other sites are refused", async ({ page, request }) => {
  const html = await page.evaluate(async () => (await Promise.all(["/", "/app.js", "/api/status"].map((u) => fetch(u).then((r) => r.text())))).join());
  expect(html).not.toContain("test-key");
  const r = await request.post("/api/chat", { headers: { Origin: "https://evil.example" }, data: { messages: [{ role: "user", content: "x" }] } });
  expect(r.status()).toBe(403);
});

test("settings and theme are saved, bad values are corrected", async ({ page }) => {
  await page.click("#settingsBtn");
  await page.fill("#setTemp", "9"); await page.fill("#setMaxTokens", "");
  await page.click("#settingsSave");
  await page.click("#themeBtn");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.click("#settingsBtn");
  await expect(page.locator("#setTemp")).toHaveValue("2");
  await expect(page.locator("#setMaxTokens")).toHaveValue("2048");
});

test("a long chat scrolls inside the page and follows new text only at the bottom", async ({ page }) => {
  await say(page, "slow long story");
  await expect(answer(page).locator(".content")).toContainText("word100");
  await page.click("#sendBtn"); await done(page);
  await say(page, "slow long story again");
  await expect(answer(page).locator(".content")).toContainText("word100");
  await expect(page.locator("#sendBtn")).toBeInViewport();
  const box = page.locator("#messages");
  await box.evaluate((m) => { m.scrollTop = 0; });
  await expect(answer(page).locator(".content")).toContainText("word150");
  expect(await box.evaluate((m) => m.scrollTop)).toBe(0);
  await page.click("#sendBtn"); await done(page);
});

test("a follow-up question is searched with its meaning, not its literal words", async ({ page, request }) => {
  await upload(page);
  await say(page, "What is the refund policy?"); await done(page);
  await say(page, "and when is it late?"); await done(page);
  const asked = (await model(request)).requests.map((m) => m.at(-1).content).filter((t) => t.includes("short search query"));
  expect(asked.at(-1)).toContain("What is the refund policy?");
});

test("phone width: nothing overflows, the chat list opens", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 700 });
  await say(page, "markdown please"); await done(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await expect(page.locator("#sendBtn")).toBeInViewport();
  await page.click("#burger");
  await expect(page.locator("#newChat")).toBeInViewport();
});
