import { expect, test } from "./fixtures";
import type { JobSummary } from "../app/api";

test("jobs table combines status filters and follows refreshed job outcomes", async ({
  page,
}) => {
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
  await expect(table).toContainText("No jobs match these statuses.");
  await expect(filter("In progress")).toBeChecked();
  await filter("Completed").check();
  await expect(rows).toHaveCount(3);
  await expect(metrics("running study")).toHaveText(["$0.0456", "1:02"]);
  jobs = [];
  await page.getByRole("button", { name: "All statuses", exact: true }).click();
  await expect(table).toContainText("No jobs yet.");
  expect(submissions).toEqual([]);
});
