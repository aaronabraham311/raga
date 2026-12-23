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
    id: "0".repeat(32),
    song_id: song.id,
    status: "running",
    billing_status: "not_started",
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
});
