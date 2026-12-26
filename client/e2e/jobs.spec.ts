import { expect, test } from "./fixtures";
import type { Detail, JobSummary, Song } from "../app/api";

test("jobs table combines status filters and follows refreshed job outcomes", async ({
  page,
}) => {
  await page.clock.install();
  const statuses: JobSummary["status"][] = [
    "queued",
    "running",
    "completed",
    "failed",
    "interrupted",
    "cancelled",
  ];
  let jobs: JobSummary[] = statuses.map((status, index) => ({
    id: String(index + 1).padStart(32, "0"),
    song_id: "a".repeat(32),
    song_title: status + " study",
    status,
    created_at: "2026-12-23T15:00:00+00:00",
    activity: [],
    billing_status:
      status === "completed"
        ? "known"
        : status === "failed"
          ? "unknown"
          : "not_started",
    cost_usd:
      status === "completed" ? 0.1234 : status === "cancelled" ? 0 : null,
    duration_seconds:
      status === "completed"
        ? 125.8
        : status === "failed"
          ? 17
          : status === "interrupted"
            ? 180
            : 0,
    cancel_requested: false,
  }));
  const submissions: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST") submissions.push(request.url());
  });
  await page.route("**/api/v1/jobs?*", (route) =>
    route.fulfill({ json: jobs }),
  );
  await page.goto("/#jobs");
  await page.getByRole("button", { name: "Import song", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Import song", exact: true });
  await expect(dialog.getByLabel("Recording", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  const table = page.getByRole("table", { name: "Jobs", exact: true });
  const rows = table.locator("tbody tr");
  const filter = (name: string) =>
    page.getByRole("checkbox", { name, exact: true });
  await expect(rows).toHaveCount(6);
  await expect(table.getByRole("columnheader")).toHaveText([
    "Song",
    "Status",
    "Progress",
    "Cost",
    "Duration",
    "Submitted",
  ]);
  const metrics = (name: string) =>
    table.getByRole("row", { name: new RegExp(name) }).locator("td.job-metric");
  await expect(metrics("completed study")).toHaveText(["$0.1234", "2:05"]);
  await expect(metrics("failed study")).toHaveText(["Unknown", "0:17"]);
  await expect(metrics("cancelled study")).toHaveText(["$0.0000", "0:00"]);
  await expect(metrics("interrupted study")).toHaveText(["—", "3:00"]);
  await expect(metrics("queued study")).toHaveText(["Pending", "Pending"]);
  await expect(metrics("running study")).toHaveText(["Pending", "Pending"]);
  await filter("Failed").check();
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText("failed study");
  await filter("Completed").check();
  await expect(rows).toHaveCount(2);
  await filter("In progress").check();
  await expect(rows).toHaveCount(4);
  await expect(
    table.getByRole("link", { name: "queued study" }),
  ).toHaveAttribute("href", "#job/" + jobs[0].id);
  await filter("Failed").uncheck();
  await expect(rows).toHaveCount(3);
  await page.getByRole("button", { name: "All statuses", exact: true }).click();
  await expect(rows).toHaveCount(6);
  await expect(filter("Completed")).not.toBeChecked();
  await filter("Interrupted").check();
  await filter("Cancelled").focus();
  await page.keyboard.press("Space");
  await expect(rows).toHaveCount(2);
  await expect(rows).toContainText(["interrupted study", "cancelled study"]);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByRole("button", { name: "Import song", exact: true }),
  ).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
  const scroller = page.getByRole("region", {
    name: "Jobs table",
    exact: true,
  });
  expect(
    await scroller.evaluate(
      (element) => element.scrollWidth > element.clientWidth,
    ),
  ).toBe(true);
  await page.getByRole("button", { name: "All statuses", exact: true }).click();
  await filter("In progress").check();
  await expect(rows).toHaveCount(2);
  jobs = jobs.map((job) =>
    job.status === "queued" || job.status === "running"
      ? {
          ...job,
          status: "completed",
          billing_status: "known",
          cost_usd: 0.0456,
          duration_seconds: 62,
        }
      : job,
  );
  await page.clock.runFor(3000);
  await expect(table).toContainText("No jobs match these statuses.");
  await expect(filter("In progress")).toBeChecked();
  await filter("Completed").check();
  await expect(rows).toHaveCount(3);
  await expect(metrics("running study")).toHaveText(["$0.0456", "1:02"]);
  jobs = [];
  await page.clock.runFor(3000);
  await page.getByRole("button", { name: "All statuses", exact: true }).click();
  await expect(table).toContainText("No jobs yet.");
  expect(submissions).toEqual([]);
});

test("song notices isolate jobs and preserve the player through errors and terminal states", async ({
  page,
  request,
}) => {
  await page.clock.install();
  test.setTimeout(60000);
  const songs: Song[] = await (await request.get("/api/v1/songs")).json();
  const target = songs.find((song) => song.title === "Dusk on the Ghats")!;
  const detail: Detail = await (
    await request.get("/api/v1/songs/" + target.id)
  ).json();
  const current = detail.versions.at(-1)!.id;
  const job: JobSummary = {
    id: "e".repeat(32),
    song_id: target.id,
    song_title: target.title,
    created_at: "2026-12-24T00:00:00Z",
    status: "queued",
    activity: [],
    billing_status: "not_started",
    duration_seconds: 0,
    cancel_requested: false,
  };
  const unrelated: JobSummary = {
    ...job,
    id: "f".repeat(32),
    song_id: songs.find((song) => song.id !== target.id)!.id,
  };
  let unavailable = false;
  let visible = false;
  const writes: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST") writes.push(request.url());
  });
  await page.route("**/api/v1/jobs?*", (route) =>
    unavailable
      ? route.fulfill({ status: 503 })
      : route.fulfill({ json: visible ? [unrelated, job] : [unrelated] }),
  );
  const initialJobs = page.waitForResponse("**/api/v1/jobs?*");
  await page.goto("/#song/" + target.id + "/" + current);
  await (await initialJobs).finished();
  const notice = page.getByRole("region", {
    name: "Arrangement job",
    exact: true,
  });
  const versions = page.getByLabel("Arrangement version");
  await expect(
    page.getByRole("button", { name: "Play", exact: true }),
  ).toBeEnabled();
  await expect(notice).toHaveCount(0);
  visible = true;
  await page.clock.runFor(3000);
  await expect(notice).toContainText("Waiting for the worker");
  await expect(notice.getByRole("link", { name: "View job" })).toHaveAttribute(
    "href",
    "#job/" + job.id,
  );
  job.status = "running";
  job.activity = [
    { stage: "listening", clip_seconds: 6, started_at: job.created_at },
  ];
  await page.clock.runFor(3000);
  await expect(notice).toContainText("Reviewing 6 seconds of audio");
  job.cancel_requested = true;
  await page.clock.runFor(3000);
  await expect(notice).toContainText("Stopping at the next safe point");
  unavailable = true;
  await page.clock.runFor(3000);
  await expect(page.getByRole("main").getByRole("alert")).toContainText(
    "Job updates paused",
  );
  await expect(notice).toContainText("Stopping at the next safe point");
  await expect(versions).toHaveValue(current);
  unavailable = false;
  await page.getByRole("button", { name: "Refresh jobs" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toHaveCount(0);
  for (const [status, text] of [
    ["failed", "Couldn’t finish the arrangement"],
    ["interrupted", "Arrangement interrupted"],
    ["cancelled", "Arrangement cancelled"],
  ] as const) {
    job.status = status;
    job.cancel_requested = false;
    await page.clock.runFor(3000);
    await expect(notice).toContainText(text);
    await expect(
      page.getByRole("button", { name: "New arrangement", exact: true }),
    ).toBeVisible();
    await expect(versions).toHaveValue(current);
  }
  job.status = "completed";
  job.song_version_id = detail.versions[0].id;
  await page.clock.runFor(3000);
  await expect(notice).toHaveCount(0);
  await expect(versions).toHaveValue(current);
  await page.goto("/#song/" + target.id);
  await expect(versions).toHaveValue(current);
  await expect(notice).toHaveCount(0);
  await versions.selectOption(detail.versions[0].id);
  await expect(versions).toHaveValue(job.song_version_id);
  await expect(notice).toHaveCount(0);
  job.song_version_id = current;
  await page.clock.runFor(3000);
  await expect(
    notice.getByRole("link", { name: "Open arrangement" }),
  ).toBeVisible();
  await expect(versions).toHaveValue(detail.versions[0].id);
  await notice.getByRole("link", { name: "Open arrangement" }).click();
  await expect(versions).toHaveValue(job.song_version_id);
  await expect(notice).toHaveCount(0);
  job.song_version_id = "a".repeat(32);
  await page.reload();
  await expect(
    page.getByRole("button", { name: "Play", exact: true }),
  ).toBeEnabled();
  await expect(notice).toHaveCount(0);
  expect(writes).toEqual([]);
});
