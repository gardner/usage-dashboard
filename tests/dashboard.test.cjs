// Optional browser checks. All requests, including refresh, use local fixtures.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");

let browser;
before(async () => {
  browser = await chromium.launch();
});
after(async () => {
  await browser?.close();
});

async function dashboard(t, sources, width = 1250) {
  const page = await browser.newPage({
    viewport: { width, height: 850 },
    timezoneId: "Pacific/Auckland",
  });
  t.after(() => page.close());
  await page.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (["/api/state", "/api/refresh"].includes(url.pathname)) {
      return route.fulfill({ json: { started: Date.now() / 1000, pending: [], sources } });
    }
    const name = path.basename(url.pathname) || "index.html";
    return route.fulfill({ path: path.join(__dirname, "../static", name) });
  });
  await page.goto("http://meter.test/");
  await page.waitForSelector("#limits button", { timeout: 3000 });
  return page;
}

const windowOf = (name, left, reset = null) => ({ name, left, reset });

test("model quotas stay separate by period and pool, excluding Z.AI tool calls", async (t) => {
  const page = await dashboard(t, {
    claude: {
      value: [windowOf("5-hour", 99), windowOf("Weekly", 24), windowOf("Weekly · Fable", 80)],
    },
    agy: {
      value: [
        windowOf("Gemini · 5-hour", 60),
        windowOf("Gemini · Weekly", 17),
        windowOf("Claude + GPT · Weekly", 100),
      ],
    },
    zai: {
      value: [
        { ...windowOf("Monthly · tools", 75), remaining: 3000, total: 4000 },
        windowOf("Weekly", 0),
        windowOf("5-hour", 100),
      ],
    },
    alibaba: { value: [windowOf("Monthly", 13.8), windowOf("Daily", 42)] },
  });
  const table = page.locator("#limits table");
  assert.deepEqual(
    (await table.locator("thead th").allTextContents()).map((x) => x.trim()),
    ["Provider", "Weekly", "Monthly", "Daily", "5-hour"],
  );
  const cells = async (id) =>
    table
      .locator(`tr[data-detail="${id}"] td`)
      .evaluateAll((nodes) =>
        nodes.map((cell) =>
          Array.from(cell.querySelectorAll(".reading"), (r) => r.innerText.replace(/\s+/g, " ")),
        ),
      );
  assert.deepEqual(await cells("claude"), [["24% Overall", "80% Fable"], [], [], ["99%"]]);
  assert.deepEqual(await cells("agy"), [
    ["17% Gemini", "100% Claude + GPT"],
    [],
    [],
    ["60% Gemini"],
  ]);
  assert.deepEqual(await cells("zai"), [["0%"], [], [], ["100% Weekly limit reached"]]);
  assert.deepEqual(await cells("alibaba"), [[], ["13.8%"], ["42%"], []]);
  await page.selectOption("#filter", "zai");
  assert.equal(await table.locator("tbody tr").count(), 1);
  await table.locator(".short-window .reading").click();
  assert.equal(await page.locator("#detail .detail-window").count(), 2);
  const details = await page.locator("#detail").innerText();
  assert.doesNotMatch(details, /tools|tool calls|4,000|Web Search/i);
  assert.match(details, /Weekly limit reached/);
});

test("a tool allowance cannot create a quota column or hide a real monthly model limit", async (t) => {
  const sources = { zai: { value: [windowOf("Monthly · tools", 100)] } };
  const page = await dashboard(t, sources, 390);
  assert.equal(await page.locator("#limits table").count(), 0);
  assert.match(await page.locator('#limits [data-detail="zai"]').innerText(), /Unavailable/);
  sources.zai.value.push(windowOf("Monthly", 36));
  await page.click("#refresh");
  await page.waitForSelector('table[data-period="Monthly"]');
  assert.deepEqual(await page.locator("#limits .reading").allInnerTexts(), ["36%"]);
});

test("phones stack periods without inventing a daily allowance", async (t) => {
  const page = await dashboard(
    t,
    {
      codex: { value: [windowOf("Weekly", 0)] },
      claude: { value: [windowOf("5-hour", 80)] },
      alibaba: { value: [windowOf("Monthly", 30)] },
    },
    360,
  );
  assert.deepEqual(
    (await page.locator("thead th:last-child").allInnerTexts()).map((x) => x.trim()),
    ["Weekly", "Monthly", "5-hour"],
  );
  assert.equal(await page.locator("tbody tr").count(), 3);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.setViewportSize({ width: 1280, height: 850 });
  await page.waitForFunction(() => document.querySelectorAll("table").length === 1);
  assert.equal(await page.locator(".absent").count(), 6);
});

test("stale, expired and manual readings are distinct from 0% and missing data", async (t) => {
  const page = await dashboard(t, {
    codex: { failed: true, value: [windowOf("Weekly", 27), windowOf("5-hour", 99, 1)] },
    alibaba: { failed: true },
  });
  const row = page.locator('tr[data-detail="codex"]');
  assert.match(await row.innerText(), /Stale/);
  assert.match(await row.innerText(), /27%/);
  assert.match(await row.innerText(), /Expired/);
  assert.equal(await row.locator(".countdown").count(), 0);
  await page.locator('button[data-detail="alibaba"]').click();
  await page.fill('[name="used"]', "12");
  await page.fill('[name="total"]', "100");
  await page.click("#credit-form button");
  const manual = page.locator('tr[data-detail="alibaba"]');
  assert.match(await manual.innerText(), /Manual/);
  assert.match(await manual.innerText(), /Plan cycle/);
  assert.match(await manual.innerText(), /88%/);
  assert.doesNotMatch(await page.locator("thead").innerText(), /Monthly/);
});

test("only a matching exhausted week greys out a five-hour reading", async (t) => {
  const sources = {
    codex: { value: [windowOf("Weekly", 0, 1), windowOf("5-hour", 90)] },
    claude: { value: [windowOf("Weekly · Fable", 0), windowOf("5-hour", 75)] },
    agy: {
      value: [
        windowOf("Gemini · 5-hour", 100, Math.floor(Date.now() / 1000) + 7200),
        windowOf("Claude + GPT · 5-hour", 95),
        windowOf("Claude + GPT · Weekly", 0.1),
        windowOf("Gemini · Weekly", 0),
      ],
    },
    zai: {
      value: [windowOf("Weekly", 0), windowOf("Monthly · tools", 50), windowOf("5-hour", 100)],
    },
  };
  const page = await dashboard(t, sources);
  const grey = () =>
    page
      .locator("#limits .reading")
      .evaluateAll((readings) =>
        readings
          .filter((el) => getComputedStyle(el).filter === "grayscale(1)")
          .map((el) => [
            el.closest("tr").dataset.detail,
            el.querySelector("b").textContent,
            el.querySelector(".pool")?.textContent,
          ]),
      );
  const expected = [
    ["agy", "100%", "Gemini"],
    ["zai", "100%", undefined],
  ];
  assert.deepEqual(await grey(), expected);
  const gemini = page.locator('tr[data-detail="agy"] .short-window .reading').first();
  assert.match(await gemini.innerText(), /Weekly limit reached/);
  assert.equal(await gemini.locator(".countdown").count(), 1);
  await gemini.click();
  const detail = page.locator(".detail-window").filter({ hasText: "Gemini · 5-hour" });
  assert.equal(await detail.evaluate((el) => getComputedStyle(el).filter), "grayscale(1)");
  await page.click("#close");
  await page.setViewportSize({ width: 390, height: 850 });
  await page.waitForSelector('table[data-period="5-hour"]');
  assert.deepEqual(await grey(), expected);
  sources.agy.value[3].left = 10;
  sources.zai.value[0].left = 80;
  await page.click("#refresh");
  await page.waitForFunction(
    () => !document.querySelector("#limits").innerText.includes("Weekly limit reached"),
  );
  assert.deepEqual(await grey(), []);
});

const metered = ["alibaba", "claude", "codex", "zai"];

function activitySources() {
  const dates = Array.from({ length: 30 }, (_, i) =>
    new Date(Date.UTC(2026, 8, 3 + i)).toISOString().slice(0, 10),
  );
  const daily = {};
  for (const id of [...metered, "agy"])
    daily[id] = dates.map(() => ({ input: 0, output: 0, cache: 0, calls: 0, steps: 0 }));
  Object.assign(daily.codex[0], { input: 300, output: 100, cache: 50, calls: 1 });
  Object.assign(daily.zai[28], { input: 400, output: 24, cache: 200, calls: 2 });
  Object.assign(daily.codex[29], { input: 1000, output: 130, cache: 70, calls: 3 });
  Object.assign(daily.claude[29], { input: 300, output: 20, cache: 180, calls: 1 });
  Object.assign(daily.alibaba[29], { input: 1500, output: 50, cache: 450, calls: 1 });
  Object.assign(daily.agy[29], { calls: 10, steps: 5000 });
  return {
    activity: { value: { dates, daily, errors: [] } },
    zai: { value: [{ ...windowOf("Monthly · tools", 75), remaining: 3000, total: 4000 }] },
  };
}

test("the calendar shows 30 NZ dates across months and counts only tokens", async (t) => {
  const sources = activitySources();
  const page = await dashboard(t, sources, 360);
  const days = page.locator("#chart .heat-day");
  assert.deepEqual(
    await days.evaluateAll((nodes) => nodes.map((el) => el.dataset.date).sort()),
    sources.activity.value.dates,
  );
  const label = (date) =>
    page.locator(`#chart .heat-day[data-date="${date}"]`).getAttribute("aria-label");
  assert.match(await label("2026-09-03"), /\b400 tokens\b/);
  assert.match(await label("2026-09-30"), /\b0 tokens\b/);
  assert.match(await label("2026-10-01"), /\b424 tokens\b/);
  assert.match(await label("2026-10-02"), /\b3,000 tokens\b/);
  assert.equal(await page.getAttribute("#total", "title"), "3,824 tokens");
  assert.equal(await days.first().evaluate((el) => el.style.gridColumnStart), "4");
  assert.equal(await days.nth(1).getAttribute("data-level"), "0");
  assert.equal(await days.last().getAttribute("data-level"), "5");
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
});

test("activity filters add providers and retain the selection and cache reads in bar view", async (t) => {
  const page = await dashboard(t, activitySources());
  const provider = (id) => page.locator(`#legend input[data-provider="${id}"]`);
  const selected = () =>
    page
      .locator("#legend input[data-provider]:checked")
      .evaluateAll((nodes) => nodes.map((el) => el.dataset.provider).sort());
  const total = () => page.getAttribute("#total", "title");
  assert.deepEqual(await selected(), metered);
  assert.equal(await provider("agy").count(), 0);
  for (const id of metered) await provider(id).press("Space");
  assert.equal(await total(), "");
  assert.match(await page.locator("#chart").innerText(), /Select a provider/);
  await provider("codex").press("Space");
  assert.equal(await total(), "1,530 tokens");
  await provider("claude").press("Space");
  assert.equal(await total(), "1,850 tokens");
  await page.locator("#cache").press("Space");
  assert.equal(await total(), "2,150 tokens");
  assert.match(
    await page.getAttribute('.heat-day[data-date="2026-10-02"]', "aria-label"),
    /\b1,700 tokens\b/,
  );
  await page.click('[data-view="bars"]');
  await page.click('#ranges [data-range="7"]');
  assert.equal(await page.locator("#chart .column").count(), 7);
  assert.deepEqual(await selected(), ["claude", "codex"]);
  assert.equal(await total(), "1,700 tokens");
  await page.click('[data-view="calendar"]');
  assert.equal(await total(), "2,150 tokens");
  assert.equal(await page.locator(".heat-day").count(), 30);
  await page.click("#select-all");
  assert.deepEqual(await selected(), metered);
  assert.equal(await total(), "4,774 tokens");
});

test("selection drives the tooltip and survives a refresh with missing counts", async (t) => {
  const sources = activitySources();
  sources.activity.value.errors = ["alibaba"];
  const page = await dashboard(t, sources);
  assert.ok(await page.isDisabled('[data-provider="alibaba"]'));
  assert.equal(await page.getAttribute("#total", "title"), "2,274 tokens");
  await page.click("#select-all");
  await page.click('[data-provider="claude"]');
  await page.click("#refresh");
  const day = page.locator(".heat-day").last();
  await day.focus();
  const tooltip = page.locator("#tooltip");
  assert.ok(await tooltip.isVisible());
  assert.match(await tooltip.innerText(), /320 tokens/);
  assert.match(await tooltip.innerText(), /Claude/);
  assert.doesNotMatch(await tooltip.innerText(), /Codex|Alibaba|Z.AI/);
  await page.keyboard.press("Escape");
  assert.ok(await tooltip.isHidden());
  await page.click('[data-provider="codex"]');
  await day.click();
  assert.match(await tooltip.innerText(), /1,450 tokens/);
  assert.equal(await page.getAttribute("#total", "title"), "1,850 tokens");
});
