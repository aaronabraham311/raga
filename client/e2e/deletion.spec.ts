import { expect, test } from "./fixtures";
import type { Capabilities, Detail, Job } from "../app/api";

test("delete all versions, stop playback and keep another song after reload", async ({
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
  await page.goto("/");
  await page.getByText("Dusk on the Ghats").click();
  await expect(
    page.getByRole("button", { name: "Play", exact: true }),
  ).toBeEnabled();
  const songURL = page.url();
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await page.getByRole("button", { name: "Delete song", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Delete song?" });
  await expect(dialog).toContainText(
    "all arrangement versions and associated jobs",
  );
  await dialog.getByRole("button", { name: "Keep song" }).click();
  await expect(page).toHaveURL(songURL);
  await expect(
    page.getByRole("button", { name: "Pause", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Delete song", exact: true }).click();
  await dialog
    .getByRole("button", { name: "Delete song", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Library", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("Dusk on the Ghats", { exact: true }),
  ).toHaveCount(0);
  expect(
    await page.evaluate(() =>
      (window as unknown as { media: HTMLMediaElement[] }).media.every(
        (element) => element.paused,
      ),
    ),
  ).toBe(true);
  await page.reload();
  await expect(
    page.getByText("Dusk on the Ghats", { exact: true }),
  ).toHaveCount(0);
  await page.getByText("Paper Boats", { exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Play", exact: true }),
  ).toBeEnabled();
});

test("cancel active work, wait for terminal state, then explicitly delete its jobs", async ({
  page,
  request,
  baseURL,
}) => {
  await page.goto("/");
  const config: Capabilities = await (
    await request.get(baseURL + "/api/v1/capabilities")
  ).json();
  const songs: Detail[] = await (
    await request.get(baseURL + "/api/v1/songs")
  ).json();
  const song = songs.find((song) => song.title === "Dusk on the Ghats")!;
  const headers = { Origin: baseURL!, "X-Raga-Studio": "1" };
  const result = await request.post(baseURL + `/api/v1/songs/${song.id}/jobs`, {
    headers,
    data: {
      request_id: crypto.randomUUID(),
      model: config.models[1],
      budget_usd: 1,
      regenerate: true,
    },
  });
  expect(result.ok()).toBe(true);
  const job: Job = await result.json();
  await page.goto("/#song/" + song.id);
  await page.getByRole("button", { name: "Delete song", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Delete song?" });
  const remove = dialog.getByRole("button", {
    name: "Delete song",
    exact: true,
  });
  await expect(remove).toBeDisabled();
  await dialog.getByRole("button", { name: "Cancel job", exact: true }).click();
  await expect(remove).toBeEnabled();
  expect((await request.get(baseURL + `/api/v1/songs/${song.id}`)).ok()).toBe(
    true,
  );
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
  await remove.click();
  await expect(
    page.getByRole("heading", { name: "Library", exact: true }),
  ).toBeVisible();
  expect((await request.get(baseURL + "/api/v1/jobs/" + job.id)).status()).toBe(
    404,
  );
  await page.getByRole("link", { name: /^Jobs/ }).click();
  await expect(
    page.getByRole("table", { name: "Jobs", exact: true }),
  ).toContainText("No jobs yet");
});

test("delete errors remain actionable and stale job data cannot bypass the server", async ({
  page,
  request,
  baseURL,
}) => {
  await page.goto("/");
  await page.getByText("Paper Boats", { exact: true }).click();
  await page.getByRole("button", { name: "Delete song", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Delete song?" });
  const remove = dialog.getByRole("button", {
    name: "Delete song",
    exact: true,
  });
  await expect(remove).toBeEnabled();
  const id = page.url().split("#song/")[1].split("/")[0];
  await page.route("**/api/v1/jobs?*", (route) => route.fulfill({ json: [] }));
  const config: Capabilities = await (
    await request.get(baseURL + "/api/v1/capabilities")
  ).json();
  const result = await request.post(baseURL + `/api/v1/songs/${id}/jobs`, {
    headers: { Origin: baseURL!, "X-Raga-Studio": "1" },
    data: {
      request_id: crypto.randomUUID(),
      model: config.models[1],
      budget_usd: 1,
      regenerate: true,
    },
  });
  expect(result.ok()).toBe(true);
  const job: Job = await result.json();
  await remove.click();
  await expect(dialog.getByRole("alert")).toContainText(
    "Cancel active jobs and wait",
  );
  expect((await request.get(baseURL + "/api/v1/songs/" + id)).ok()).toBe(true);
  await request.post(baseURL + `/api/v1/jobs/${job.id}/cancel`, {
    headers: { Origin: baseURL!, "X-Raga-Studio": "1" },
  });
  await expect
    .poll(async () => {
      const stopped: Job = await (
        await request.get(baseURL + `/api/v1/jobs/${job.id}`)
      ).json();
      return stopped.status;
    })
    .toBe("cancelled");
  await page.unroute("**/api/v1/jobs?*");
  await page.route("**/api/v1/songs/" + id, async (route) => {
    if (route.request().method() !== "DELETE") return route.continue();
    return route.fulfill({
      status: 503,
      json: {
        detail:
          "Song removed from the library, but file cleanup is pending. Retry deletion or restart Studio after checking disk access.",
      },
    });
  });
  await expect(remove).toBeEnabled();
  await remove.click();
  await expect(dialog.getByRole("alert")).toContainText(
    "file cleanup is pending",
  );
  await page.unroute("**/api/v1/songs/" + id);
  await remove.click();
  await expect(
    page.getByRole("heading", { name: "Library", exact: true }),
  ).toBeVisible();
});

test("stopping, unresolved billing, cleanup failures and stale updates block deletion", async ({
  page,
  request,
  baseURL,
}) => {
  const songs: Detail[] = await (
    await request.get(baseURL + "/api/v1/songs")
  ).json();
  const song = songs.find((song) => song.title === "Paper Boats")!;
  const job: Job = {
    created_at: "2026-12-23T00:00:00Z",
    id: "a".repeat(32),
    song_id: song.id,
    status: "running",
    activity: [],
    billing_status: "not_started",
    duration_seconds: 0,
    cancel_requested: true,
  };
  let snapshots = [job];
  await page.route("**/api/v1/jobs?*", (route) =>
    route.fulfill({
      json: snapshots.map((job) => ({
        ...job,
        song_title: song.title,
        created_at: "2026-12-23T15:00:00Z",
      })),
    }),
  );
  await page.goto("/#song/" + song.id);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Delete song", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Delete song?" });
  const remove = dialog.getByRole("button", {
    name: "Delete song",
    exact: true,
  });
  await expect(
    dialog.getByRole("button", { name: "Stopping…", exact: true }),
  ).toBeDisabled();
  await expect(remove).toBeDisabled();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
  snapshots = [
    {
      ...job,
      status: "interrupted",
      billing_status: "unknown",
      cleanup_confirmed: false,
    },
  ];
  await expect(dialog).toContainText("Resolve unknown job billing");
  await expect(dialog).toContainText("Confirm remote sandbox cleanup");
  await expect(remove).toBeDisabled();
  await page.unroute("**/api/v1/jobs?*");
  await page.route("**/api/v1/jobs?*", (route) =>
    route.fulfill({ status: 503 }),
  );
  await expect(dialog.getByRole("alert")).toContainText("Job updates paused");
  await expect(remove).toBeDisabled();
  await page.unroute("**/api/v1/jobs?*");
  await dialog.getByRole("button", { name: "Refresh jobs" }).click();
  await expect(remove).toBeEnabled();
  await dialog.getByRole("button", { name: "Keep song" }).click();
  await page.route("**/api/v1/capabilities", async (route) => {
    const response = await route.fetch();
    const config: Capabilities = await response.json();
    await route.fulfill({ json: { ...config, imports: false } });
  });
  await page.reload();
  await expect(
    page.getByRole("button", { name: "Play", exact: true }),
  ).toBeEnabled();
  await expect(
    page.getByRole("button", { name: "Delete song", exact: true }),
  ).toHaveCount(0);
});

test("delete a source-only song without submitting generation", async ({
  page,
  request,
  baseURL,
}) => {
  const songs = await (await request.get(baseURL + "/api/v1/songs")).json();
  const original: Detail = await (
    await request.get(baseURL + "/api/v1/songs/" + songs[0].id)
  ).json();
  const version = await (
    await request.get(
      baseURL + "/api/v1/song-versions/" + original.versions[0].id,
    )
  ).json();
  const wav = await (
    await request.get(baseURL + version.artifacts.source)
  ).body();
  wav.writeInt16LE(1234, wav.length - 2);
  const imported = await request.post(baseURL + "/api/v1/songs", {
    headers: { Origin: baseURL!, "X-Raga-Studio": "1" },
    multipart: {
      title: "Source-only study",
      audio: { name: "source.wav", mimeType: "audio/wav", buffer: wav },
    },
  });
  expect(imported.ok()).toBe(true);
  const song: Detail = await imported.json();
  expect(song.version_count).toBe(0);
  const writes: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST") writes.push(request.url());
  });
  await page.goto("/#song/" + song.id);
  await page.getByRole("button", { name: "Delete song", exact: true }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Delete song", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Library", exact: true }),
  ).toBeVisible();
  expect(
    (await request.get(baseURL + "/api/v1/songs/" + song.id)).status(),
  ).toBe(404);
  expect(writes).toEqual([]);
});

test("library deletion preserves search and view, supports keyboard and narrow layouts", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "List view", exact: true }).click();
  await page.getByRole("searchbox", { name: "Search songs" }).fill("malabar");
  const removeRain = page.getByRole("button", {
    name: "Delete Malabar Rain",
    exact: true,
  });
  await removeRain.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Delete song?" });
  await expect(dialog).toContainText("Malabar Rain");
  await dialog.getByRole("button", { name: "Keep song", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Library", exact: true }),
  ).toBeVisible();
  await expect(removeRain).toBeFocused();
  await removeRain.click();
  await page.route("**/api/v1/songs/*", (route) =>
    route.request().method() === "DELETE"
      ? route.fulfill({
          status: 503,
          json: { detail: "File cleanup is pending. Retry deletion." },
        })
      : route.continue(),
  );
  await dialog
    .getByRole("button", { name: "Delete song", exact: true })
    .click();
  await expect(dialog.getByRole("alert")).toContainText(
    "File cleanup is pending",
  );
  await page.unroute("**/api/v1/songs/*");
  await dialog
    .getByRole("button", { name: "Delete song", exact: true })
    .click();
  await expect(dialog).toHaveCount(0);
  await expect(removeRain).toHaveCount(0);
  await expect(page.getByRole("searchbox")).toHaveValue("malabar");
  await expect(
    page.getByRole("button", { name: "List view", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await expect(
    page.getByText("No songs match your search.", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Clear search", exact: true }).click();
  await page.getByRole("button", { name: "Grid view", exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  const removeLight = page.getByRole("button", {
    name: "Delete First Light",
    exact: true,
  });
  await removeLight.focus();
  await page.keyboard.press("Enter");
  await expect(dialog).toContainText("First Light");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
  await dialog
    .getByRole("button", { name: "Delete song", exact: true })
    .click();
  await expect(removeLight).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Grid view", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Library", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Delete First Light", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Delete Malabar Rain", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Delete Paper Boats", exact: true }),
  ).toBeVisible();
  await page.route("**/api/v1/capabilities", async (route) => {
    const response = await route.fetch();
    const config: Capabilities = await response.json();
    await route.fulfill({ json: { ...config, imports: false } });
  });
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Library", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: /^Delete / })).toHaveCount(0);
});

test("library deletion cancels and waits without opening the song page", async ({
  page,
  request,
  baseURL,
}) => {
  const config: Capabilities = await (
    await request.get(baseURL + "/api/v1/capabilities")
  ).json();
  const songs = await (await request.get(baseURL + "/api/v1/songs")).json();
  const song = songs.find(
    (song: Detail) => song.title === "Dusk on the Ghats",
  )!;
  const response = await request.post(
    baseURL + `/api/v1/songs/${song.id}/jobs`,
    {
      headers: { Origin: baseURL!, "X-Raga-Studio": "1" },
      data: {
        request_id: crypto.randomUUID(),
        model: config.models[1],
        budget_usd: 1,
        regenerate: true,
      },
    },
  );
  expect(response.ok()).toBe(true);
  const job: Job = await response.json();
  await page.goto("/");
  await page
    .getByRole("button", { name: "Delete Dusk on the Ghats", exact: true })
    .click();
  const dialog = page.getByRole("dialog", { name: "Delete song?" });
  const remove = dialog.getByRole("button", {
    name: "Delete song",
    exact: true,
  });
  await expect(remove).toBeDisabled();
  await expect(page).toHaveURL(baseURL + "/");
  await dialog.getByRole("button", { name: "Cancel job", exact: true }).click();
  await expect(remove).toBeEnabled();
  expect((await request.get(baseURL + "/api/v1/songs/" + song.id)).ok()).toBe(
    true,
  );
  await remove.click();
  await expect(
    page.getByRole("heading", { name: "Library", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Delete Dusk on the Ghats", exact: true }),
  ).toHaveCount(0);
  expect((await request.get(baseURL + "/api/v1/jobs/" + job.id)).status()).toBe(
    404,
  );
});
