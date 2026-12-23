import type { Locator } from "@playwright/test";
import type { Job, Song } from "../app/api";
import { expect, test } from "./fixtures";

function animatedElements(locator: Locator) {
  return locator.evaluate(
    (root) =>
      [root, ...root.querySelectorAll("*")].filter((element) => {
        const style = getComputedStyle(element);
        return (
          style.animationName !== "none" &&
          style.animationDuration
            .split(",")
            .some((time) => parseFloat(time) > 0)
        );
      }).length,
  );
}

test("progress keeps controls stable and respects reduced motion", async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const songs: Song[] = await (await request.get("/api/v1/songs")).json();
  const song = songs.find((song) => song.title === "Dusk on the Ghats")!;
  const job: Job = {
    created_at: "2026-12-23T00:00:00Z",
    id: "0".repeat(32),
    song_id: song.id,
    status: "running",
    billing_status: "not_started",
    duration_seconds: 0,
    cancel_requested: false,
    activity: [
      { stage: "preparing", started_at: "2026-12-23T00:00:00Z" },
      { stage: "arranging", turn: 1, started_at: "2026-12-23T00:00:01Z" },
    ],
  };
  await page.route("**/api/v1/jobs/" + job.id + "/events", (route) =>
    route.fulfill({
      contentType: "text/event-stream",
      body: "data: " + JSON.stringify(job) + "\n\n",
    }),
  );
  await page.route("**/api/v1/jobs/" + job.id, (route) =>
    route.fulfill({ json: job }),
  );
  await page.goto("/#job/" + job.id);
  const heading = page.getByRole("heading", { level: 2 });
  const history = page.getByLabel("Recent activity");
  const cancel = page.getByRole("button", { name: "Cancel job" });
  await expect(heading).toHaveText("Planning the guitar part");
  await expect.poll(() => animatedElements(heading)).toBeGreaterThan(0);
  await expect.poll(() => animatedElements(history)).toBeGreaterThan(0);
  const planning = (await cancel.boundingBox())!;
  const title = (await heading.boundingBox())!;
  expect((await history.boundingBox())!.y).toBeGreaterThanOrEqual(
    title.y + title.height,
  );

  job.activity!.push(
    { stage: "extracting", turn: 1, started_at: "2026-12-23T00:00:02Z" },
    {
      stage: "listening",
      turn: 2,
      clip_seconds: 6,
      started_at: "2026-12-23T00:00:03Z",
    },
  );
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.reload();
  await expect(heading).toHaveText("Reviewing 6 seconds of audio");
  await expect(history).toContainText("Preparing an audio excerpt");
  await expect.poll(() => animatedElements(page.getByRole("main"))).toBe(0);
  expect(Math.abs((await cancel.boundingBox())!.y - planning.y)).toBeLessThan(
    2,
  );
  const reviewing = (await heading.boundingBox())!;
  expect((await history.boundingBox())!.y).toBeGreaterThanOrEqual(
    reviewing.y + reviewing.height,
  );
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  job.narration = [
    {
      turn: 1,
      error: false,
      text: "Mapping bass movement for chord choices.",
      created_at: "2026-12-23T00:00:01Z",
    },
  ];
  job.activity!.push({
    stage: "arranging",
    turn: 5,
    started_at: "2026-12-23T00:00:05Z",
  });
  await page.reload();
  await expect(heading).toHaveText("Planning the guitar part");
  await expect(history).toContainText(
    "Mapping bass movement for chord choices.",
  );
});

test("saved narration arrives over SSE, survives reload and remains after cancel", async ({
  page,
  request,
  baseURL,
}) => {
  const songs: Song[] = await (await request.get("/api/v1/songs")).json();
  const created = await request.post(`/api/v1/songs/${songs[0].id}/jobs`, {
    headers: { Origin: baseURL!, "X-Raga-Studio": "1" },
    data: {
      request_id: crypto.randomUUID(),
      model: {
        model_id: "fixture/acoustic",
        provider: null,
        reasoning_effort: "low",
      },
      budget_usd: 1,
      regenerate: true,
    },
  });
  expect(created.ok()).toBeTruthy();
  const job: Job = await created.json();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/#job/" + job.id);
  const heading = page.getByRole("heading", { level: 2 });
  const text = "Preparing an opening excerpt for the arranger to review.";
  await expect(heading).toHaveText(text, { timeout: 15000 });
  await page.reload();
  await expect(heading).toHaveText(text);
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.getByRole("button", { name: "Cancel job" }).click();
  await expect(heading).toHaveText("Arrangement cancelled", { timeout: 10000 });
  await expect(page.getByLabel("Recent activity")).toContainText(text);
});

test("total time spans steps and reloads then freezes at the saved finish", async ({
  page,
  request,
}) => {
  await page.clock.install({ time: new Date("2026-12-23T00:02:00Z") });
  const songs: Song[] = await (await request.get("/api/v1/songs")).json();
  const job: Job = {
    id: "1".repeat(32),
    song_id: songs[0].id,
    created_at: "2026-12-23T00:00:00Z",
    status: "running",
    billing_status: "not_started",
    duration_seconds: 0,
    cancel_requested: false,
    activity: [
      { stage: "arranging", turn: 10, started_at: "2026-12-23T00:01:53Z" },
    ],
  };
  await page.route("**/api/v1/jobs/" + job.id + "/events", (route) =>
    route.fulfill({
      contentType: "text/event-stream",
      body: "data: " + JSON.stringify(job) + "\n\n",
    }),
  );
  await page.route("**/api/v1/jobs/" + job.id, (route) =>
    route.fulfill({ json: job }),
  );
  await page.setViewportSize({ width: 320, height: 844 });
  await page.goto("/#job/" + job.id);
  const total = page.getByRole("timer", { name: "Total job time" });
  const step = page.getByRole("timer", { name: "Time on this step" });
  await expect(total).toHaveText("Total 2:00");
  await expect(step).toHaveText("Step 0:07");
  await page.clock.runFor(3000);
  await expect(total).toHaveText("Total 2:03");
  job.activity!.push({
    stage: "listening",
    turn: 11,
    started_at: "2026-12-23T00:02:03Z",
  });
  await page.reload();
  await expect(step).toHaveText("Step 0:00");
  await expect(total).toHaveText("Total 2:03");
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(320);
  job.status = "cancelled";
  job.finished_at = "2026-12-23T00:02:04Z";
  await page.reload();
  await expect(total).toHaveText("Total 2:04");
  await expect(step).toHaveCount(0);
  await page.clock.runFor(5000);
  await expect(total).toHaveText("Total 2:04");
});
