import { expect, test, type Page } from "./fixtures";
import { readFile } from "node:fs/promises";

const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });
const seek = (page: Page) => page.getByRole("slider", { name: "Seek" });
const clock = (page: Page) => seek(page).inputValue().then(Number);

async function openSong(page: Page) {
  await page.goto("/");
  await page.getByText("Dusk on the Ghats").click();
  await expect(button(page, "Play")).toBeEnabled();
}

test("find, switch and reopen a saved version without generating", async ({
  page,
}) => {
  const writes: string[] = [];
  page.on("request", (req) => {
    if (req.method() === "POST") writes.push(req.url());
  });
  await page.goto("/");
  await button(page, "List view").click();
  await page.getByRole("searchbox").fill("ghats");
  await expect(page.locator("main a")).toHaveCount(1);
  await page.getByText("Dusk on the Ghats").click();
  await expect(page.getByText(/Capo 2/)).toBeVisible();
  await page.getByLabel("Arrangement version").selectOption({ index: 0 });
  await expect(page.getByText(/No capo/)).toBeVisible();
  await page.reload();
  await expect(page.getByText(/No capo/)).toBeVisible();
  await button(page, "Guide").click();
  await expect(page.getByText(/Pick softly/)).toBeVisible();
  await page.keyboard.press("Escape");
  await button(page, "Play").click();
  await expect.poll(() => clock(page)).toBeGreaterThan(0.1);
  await button(page, "Pause").click();
  await button(page, "Export").click();
  for (const [label, file] of [
    ["Performance JSON", "part.json"],
    ["Guitar WAV", "guitar.wav"],
    ["Source WAV", "source.wav"],
  ]) {
    const pending = page.waitForEvent("download");
    await page.getByRole("link", { name: label }).click();
    const download = await pending;
    expect(download.suggestedFilename()).toBe(file);
    const data = await readFile(await download.path());
    if (file.endsWith("json")) {
      expect(JSON.parse(data.toString()).score.capo).toBe(0);
      expect(JSON.parse(data.toString()).schema_version).toBe(2);
      expect(JSON.parse(data.toString()).score.measures).toHaveLength(8);
    } else expect(data.subarray(0, 4).toString()).toBe("RIFF");
  }
  expect(writes).toEqual([]);
});

test("saved measures follow seeks, changing meter, gaps, loops and version changes", async ({
  page,
}) => {
  await openSong(page);
  const position = page.getByTestId("measure-position");
  await expect(position).toHaveText("Before first measure");
  await page.getByLabel("Jump to measure").selectOption("1");
  expect(await clock(page)).toBe(2);
  await expect(position).toHaveText("Measure 2 of 8 · 4/4");
  await seek(page).fill("4");
  await expect(position).toHaveText("Measure 3 of 8 · 7/8");
  const bar = page.locator(".measure-lines i").filter({ hasText: "3" });
  await expect(bar).toHaveCSS("left", "0px");
  await seek(page).fill("8.25");
  await expect(position).toHaveText("Between measures");
  await seek(page).fill("16");
  await expect(position).toHaveText("After last measure");
  await expect(page.locator(".measure-lines i")).toHaveCount(0);
  await seek(page).fill("3.85");
  await button(page, "Loop").click();
  await page.getByLabel("Start", { exact: true }).fill("3.8");
  await page.getByLabel("End", { exact: true }).fill("4.3");
  await button(page, "Apply loop").click();
  await page.getByLabel("Playback speed").selectOption("0.75");
  await button(page, "Play").click();
  await expect(position).toHaveText("Measure 3 of 8 · 7/8");
  await expect(position).toHaveText("Measure 2 of 8 · 4/4");
  await button(page, "Pause").click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByLabel("Jump to measure").selectOption("4");
  expect(await clock(page)).toBe(8.5);
  await expect(position).toHaveText("Measure 5 of 8 · 3/4");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
  await page.reload();
  await expect(page.getByLabel("Jump to measure")).toBeEnabled();
  await page.getByLabel("Arrangement version").selectOption({ index: 0 });
  await expect(position).toHaveText("Before first measure");
  await expect(page.getByLabel("Jump to measure")).toBeVisible();
  await page.getByLabel("Jump to measure").selectOption("2");
  await expect(position).toHaveText("Measure 3 of 8 · 7/8");
  await expect(button(page, "Play")).toBeEnabled();
});

test("both decoded tracks share the playhead through mix, seek, loop, rate and end changes", async ({
  page,
}) => {
  await page.addInitScript(() => {
    const create = AudioContext.prototype.createMediaElementSource;
    const media: HTMLMediaElement[] = [];
    Object.assign(window, { media });
    AudioContext.prototype.createMediaElementSource = function (element) {
      media.push(element);
      return create.call(this, element);
    };
  });
  await openSong(page);
  await button(page, "Play").click();
  await expect.poll(() => clock(page)).toBeGreaterThan(0.2);
  await button(page, "Pause").click();
  const paused = await clock(page);
  await page.getByLabel("Source", { exact: true }).fill("25");
  await page.getByLabel("Guitar", { exact: true }).fill("70");
  expect(await clock(page)).toBe(paused);
  await seek(page).fill("3.9");
  await expect(page.getByText("Rest", { exact: true })).toBeVisible();
  await seek(page).fill("1");
  await expect(page.getByLabel("String 4, fret 4")).toBeVisible();
  await button(page, "Loop").click();
  await page.getByLabel("Start", { exact: true }).fill("1");
  await page.getByLabel("End", { exact: true }).fill("1.6");
  await button(page, "Apply loop").click();
  await page.getByLabel("Playback speed").selectOption("0.75");
  await button(page, "Play").click();
  await expect.poll(() => clock(page)).toBeGreaterThan(1.35);
  await expect.poll(() => clock(page)).toBeLessThan(1.25);
  const state = await page.evaluate(() => {
    const { media } = window as unknown as {
      media: HTMLMediaElement[];
    };
    const element = media.at(-1)!;
    return [
      element.duration,
      element.loop,
      element.playbackRate,
      element.preservesPitch,
    ];
  });
  expect(state[0]).toBeCloseTo(0.6, 4);
  expect(state.slice(1)).toEqual([true, 0.75, true]);
  await seek(page).fill("15.85");
  await expect(button(page, "Play")).toBeVisible();
  expect(await clock(page)).toBe(16);
  await button(page, "Play").click();
  await expect.poll(() => clock(page)).toBeLessThan(1);
});

test("import a WAV, reject invalid audio and cancel a queued or running fixture job", async ({
  page,
}) => {
  const jobs: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().endsWith("/jobs"))
      jobs.push(request.url());
  });
  await page.goto("/");
  await button(page, "Import song").click();
  const file = page.getByLabel("Recording", { exact: true });
  await file.setInputFiles({
    name: "broken.wav",
    mimeType: "audio/wav",
    buffer: Buffer.from("broken"),
  });
  await button(page, "Save to library").click();
  await expect(page.getByRole("dialog").getByRole("alert")).toContainText(
    "playable",
  );
  const wav = Buffer.alloc(44144);
  wav.write("RIFF");
  wav.writeUInt32LE(wav.length - 8, 4);
  wav.write("WAVEfmt ", 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);
  wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(22050, 24);
  wav.writeUInt32LE(44100, 28);
  wav.writeUInt16LE(2, 32);
  wav.writeUInt16LE(16, 34);
  wav.write("data", 36);
  wav.writeUInt32LE(44100, 40);
  for (let i = 0; i < 22050; i++)
    wav.writeInt16LE(Math.round(5000 * Math.sin(i / 10)), 44 + 2 * i);
  await file.setInputFiles({
    name: "Studio Sketch.wav",
    mimeType: "audio/wav",
    buffer: wav,
  });
  await button(page, "Save to library").click();
  await expect(
    page.getByRole("heading", { name: "Studio Sketch" }),
  ).toBeVisible();
  await expect(
    page.getByRole("dialog", { name: "New arrangement" }),
  ).toBeVisible();
  expect(jobs).toEqual([]);
  await page.reload();
  await expect(
    page.getByRole("dialog", { name: "New arrangement" }),
  ).toBeVisible();
  expect(jobs).toEqual([]);
  await page.getByLabel("Model and reasoning").selectOption({ index: 1 });
  await page.getByLabel("Model budget").fill("1.50");
  await page.getByRole("checkbox").check();
  const submission = page.waitForRequest(
    (r) => r.method() === "POST" && r.url().endsWith("/jobs"),
  );
  await button(page, "Generate arrangement").click();
  expect((await submission).postDataJSON()).toMatchObject({
    budget_usd: 1.5,
    model: { model_id: "fixture/slow" },
  });
  await expect(page.getByText("running", { exact: true })).toBeVisible();
  const jobURL = page.url();
  await page.getByRole("link", { name: /^Jobs/ }).click();
  await expect(
    page.getByRole("heading", { name: "Jobs", exact: true }),
  ).toBeVisible();
  const active = page.getByRole("table", { name: "Jobs", exact: true });
  await expect(
    active.getByRole("row", { name: /Studio Sketch/ }),
  ).toContainText("running");
  await page.reload();
  await active.getByRole("link", { name: /Studio Sketch/ }).click();
  await expect(page).toHaveURL(jobURL);
  await page.getByRole("link", { name: "Return to song" }).click();
  await page
    .getByRole("region", { name: "Arrangement jobs" })
    .getByRole("link", { name: /Studio Sketch/ })
    .click();
  await expect(page).toHaveURL(jobURL);
  expect(jobs).toHaveLength(1);
  await page.route("**/jobs/*/events", (route) => route.abort());
  const fallback = page.waitForResponse(/\/jobs\/[a-f0-9]{32}$/);
  await page.reload();
  expect((await fallback).ok()).toBeTruthy();
  await button(page, "Cancel job").click();
  await expect(page.getByText("cancelled", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: /^Jobs/ }).click();
  await expect(
    page.getByRole("table", { name: "Jobs", exact: true }),
  ).toContainText("cancelled");
  await page
    .getByRole("checkbox", { name: "In progress", exact: true })
    .check();
  await expect(page.getByText("No jobs match these statuses.")).toBeVisible();
  await button(page, "All statuses").click();
  await page.route("**/api/v1/jobs?*", (route) =>
    route.fulfill({ status: 503 }),
  );
  await expect(page.getByRole("main").getByRole("alert")).toContainText(
    "Job updates paused",
  );
  await expect(
    page.getByRole("table", { name: "Jobs", exact: true }),
  ).toContainText("cancelled");
  await page.unroute("**/api/v1/jobs?*");
  await button(page, "Refresh jobs").click();
  await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
  expect(jobs).toHaveLength(1);
});

test("narrow player opens a completed fixture job and retains prior versions", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openSong(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
  await button(page, "New arrangement").click();
  const dialog = page.getByRole("dialog", { name: "New arrangement" });
  await dialog.getByLabel("Model budget").fill("1");
  await dialog.getByRole("checkbox").check();
  const stream = page.waitForResponse(/\/jobs\/[^/]+\/events$/);
  const polls: string[] = [];
  page.on("request", (request) => {
    if (
      request.method() === "GET" &&
      /\/jobs\/[a-f0-9]{32}$/.test(request.url())
    )
      polls.push(request.url());
  });
  await button(page, "Generate new version").click();
  expect((await stream).headers()["content-type"]).toContain(
    "text/event-stream",
  );
  await page.reload();
  await page.getByRole("link", { name: /^Jobs/ }).click();
  await expect(
    page.getByRole("table", { name: "Jobs", exact: true }),
  ).toContainText("completed", { timeout: 15000 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
  await page
    .getByRole("table", { name: "Jobs", exact: true })
    .getByRole("link", { name: /Dusk on the Ghats/ })
    .click();
  await page.getByText("Open arrangement").click();
  expect(polls).toEqual([]);
  await expect(
    page.getByLabel("Arrangement version").locator("option"),
  ).toHaveCount(3);
  await button(page, "Play").click();
  await expect.poll(() => clock(page)).toBeGreaterThan(0.1);
  await button(page, "Pause").click();
});
