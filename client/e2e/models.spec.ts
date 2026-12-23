import type { Capabilities, Song } from "../app/api";
import { expect, test } from "./fixtures";

test("separate dropdowns default to Astra low and submit only an available pair", async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const songs: Song[] = await (await request.get("/api/v1/songs")).json();
  const song = songs.find((song) => song.title === "Dusk on the Ghats")!;
  const capabilities: Capabilities = await (
    await request.get("/api/v1/capabilities")
  ).json();
  await page.goto("/#song/" + song.id + "/arrange");
  const dialog = page.getByRole("dialog", { name: "New arrangement" });
  const model = dialog.getByLabel("Model", { exact: true });
  const reasoning = dialog.getByLabel("Reasoning", { exact: true });
  await expect(model.locator("option:checked")).toHaveText("Astra");
  await expect(reasoning.locator("option:checked")).toHaveText("Low");
  await expect(dialog.getByText("Recommended", { exact: true })).toBeVisible();
  await expect(dialog.getByRole("textbox")).toHaveCount(0);
  expect(await model.locator("option").count()).toBe(
    new Set(
      capabilities.models.map((m) => JSON.stringify([m.model_id, m.provider])),
    ).size,
  );
  await reasoning.selectOption({ label: "Medium" });
  await model.selectOption({ label: "fixture/acoustic" });
  await expect(reasoning.locator("option")).toHaveText(["Low", "High"]);
  await expect(reasoning.locator("option:checked")).toHaveText("Low");
  await reasoning.selectOption({ label: "High" });
  await model.selectOption({ label: "Astra" });
  await expect(reasoning.locator("option:checked")).toHaveText("High");
  await model.selectOption({ label: "fixture/default" });
  await expect(reasoning.locator("option")).toHaveText(["Model default"]);
  await dialog.getByRole("button", { name: "Use recommended" }).click();
  await expect(model.locator("option:checked")).toHaveText("Astra");
  await expect(reasoning.locator("option:checked")).toHaveText("Low");
  await expect(
    dialog.getByRole("button", { name: "Use recommended" }),
  ).toHaveCount(0);
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await model.selectOption({ label: "fixture/acoustic" });
  await reasoning.selectOption({ label: "High" });
  await dialog.getByRole("checkbox").check();
  const submitted = page.waitForRequest(
    (r) => r.method() === "POST" && r.url().endsWith("/jobs"),
  );
  await dialog.getByRole("button", { name: "Generate new version" }).click();
  const configuration = (await submitted).postDataJSON().model;
  expect(configuration).toEqual({
    model_id: "fixture/acoustic",
    provider: null,
    reasoning_effort: "high",
  });
  expect(capabilities.models).toContainEqual(configuration);
  await expect(
    page.getByRole("heading", { name: "Your arrangement is ready" }),
  ).toBeVisible({ timeout: 20000 });
});

test("operator-pinned providers remain distinct choices and missing recommendation is honest", async ({
  page,
  request,
}) => {
  const songs: Song[] = await (await request.get("/api/v1/songs")).json();
  await page.route("**/api/v1/capabilities", (route) =>
    route.fulfill({
      json: {
        imports: true,
        offline_fixture: true,
        models: [
          {
            model_id: "fixture/acoustic",
            provider: "one",
            reasoning_effort: "low",
          },
          {
            model_id: "fixture/acoustic",
            provider: "two",
            reasoning_effort: "high",
          },
        ],
      },
    }),
  );
  await page.goto("/#song/" + songs[0].id + "/arrange");
  const dialog = page.getByRole("dialog", { name: "New arrangement" });
  await expect(dialog.getByText("Recommended", { exact: true })).toHaveCount(0);
  const model = dialog.getByLabel("Model", { exact: true });
  await expect(model.locator("option")).toHaveText([
    "fixture/acoustic · one",
    "fixture/acoustic · two",
  ]);
  await model.selectOption({ index: 1 });
  await expect(
    dialog.getByLabel("Reasoning", { exact: true }).locator("option"),
  ).toHaveText(["High"]);
});

test("preflight blocks a known incompatible route without starting a job and recovers", async ({
  page,
  request,
}) => {
  const songs: Song[] = await (await request.get("/api/v1/songs")).json();
  const song = songs.find((song) => song.title === "Dusk on the Ghats")!;
  const submissions: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/jobs"))
      submissions.push(r.url());
  });
  await page.goto("/#song/" + song.id + "/arrange");
  const dialog = page.getByRole("dialog", { name: "New arrangement" });
  const generate = dialog.getByRole("button", { name: "Generate new version" });
  await expect(generate).toBeEnabled();
  await dialog
    .getByLabel("Model", { exact: true })
    .selectOption({ label: "fixture/limited" });
  await expect(dialog.getByRole("alert")).toContainText("1,024 output tokens");
  await expect(generate).toBeDisabled();
  expect(submissions).toEqual([]);
  expect(await (await request.get("/api/v1/jobs")).json()).toEqual([]);
  const body = {
    model: {
      model_id: "fixture/limited",
      provider: null,
      reasoning_effort: "low",
    },
  };
  const rejected = await request.post("/api/v1/songs/" + song.id + "/jobs", {
    headers: { Origin: new URL(page.url()).origin, "X-Raga-Studio": "1" },
    data: { ...body, request_id: crypto.randomUUID(), regenerate: true },
  });
  expect(rejected.status()).toBe(422);
  expect(await (await request.get("/api/v1/jobs")).json()).toEqual([]);
  await dialog.getByRole("button", { name: "Use recommended" }).click();
  await expect(generate).toBeEnabled();
  await expect(dialog.getByRole("status")).toContainText(
    "No known incompatibilities",
  );
});

test("unavailable and stale preflight responses cannot enable generation", async ({
  page,
  request,
}) => {
  const songs: Song[] = await (await request.get("/api/v1/songs")).json();
  await page.route("**/api/v1/songs/*/preflight", (route) =>
    route.fulfill({
      status: 503,
      json: {
        detail:
          "Could not verify current provider compatibility. Try checking again before starting generation.",
      },
    }),
  );
  await page.goto("/#song/" + songs[0].id + "/arrange");
  const dialog = page.getByRole("dialog", { name: "New arrangement" });
  const generate = dialog.getByRole("button", { name: "Generate new version" });
  await expect(dialog.getByRole("alert")).toContainText("Could not verify");
  await expect(generate).toBeDisabled();
  await page.unroute("**/api/v1/songs/*/preflight");
  await dialog.getByRole("button", { name: "Check again" }).click();
  await expect(generate).toBeEnabled();
  let release: (() => void) | undefined;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/v1/songs/*/preflight", async (route) => {
    if (route.request().postDataJSON().model.model_id === "fixture/acoustic") {
      await held;
      await route
        .fulfill({ json: { compatible: true, message: "Old model passed." } })
        .catch(() => {});
    } else await route.continue();
  });
  await dialog
    .getByLabel("Model", { exact: true })
    .selectOption({ label: "fixture/acoustic" });
  await expect(generate).toBeDisabled();
  await expect(dialog.getByRole("status")).toHaveText(
    "Checking model compatibility…",
  );
  await dialog
    .getByLabel("Model", { exact: true })
    .selectOption({ label: "fixture/limited" });
  await expect(dialog.getByRole("alert")).toContainText("1,024 output tokens");
  release!();
  await expect(generate).toBeDisabled();
  await expect(dialog.getByText("Old model passed.")).toHaveCount(0);
});
