import { expect, test, type Page } from "./fixtures";
import type { Capabilities, Detail, Job, Song, Version } from "../app/api";

async function checkImport(page: Page) {
  const url = page.url();
  const button = page
    .getByRole("banner")
    .getByRole("button", { name: "Import song", exact: true });
  await expect(button).toBeInViewport({ ratio: 1 });
  await button.click();
  const dialog = page.getByRole("dialog", { name: "Import song", exact: true });
  await expect(dialog.getByLabel("Recording", { exact: true })).toBeAttached();
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page).toHaveURL(url);
}

test("import stays available on source-only songs, job details and missing items", async ({
  page,
  request,
  baseURL,
}) => {
  await page.setViewportSize({ width: 390, height: 760 });
  const songs: Song[] = await (await request.get("/api/v1/songs")).json();
  const original: Detail = await (
    await request.get("/api/v1/songs/" + songs[0].id)
  ).json();
  const version: Version = await (
    await request.get("/api/v1/song-versions/" + original.versions[0].id)
  ).json();
  const wav = await (await request.get(version.artifacts.source!)).body();
  wav.writeInt16LE(1234, wav.length - 2);
  const headers = { Origin: baseURL!, "X-Raga-Studio": "1" };
  const imported = await request.post("/api/v1/songs", {
    headers,
    multipart: {
      title: "Header import study",
      audio: { name: "source.wav", mimeType: "audio/wav", buffer: wav },
    },
  });
  expect(imported.ok()).toBe(true);
  const song: Detail = await imported.json();
  expect(song.version_count).toBe(0);
  await page.goto("/#song/" + song.id);
  await expect(page.getByText(/Source saved/)).toBeVisible();
  await checkImport(page);

  const config: Capabilities = await (
    await request.get("/api/v1/capabilities")
  ).json();
  const created = await request.post(`/api/v1/songs/${song.id}/jobs`, {
    headers,
    data: {
      request_id: crypto.randomUUID(),
      model: config.models[1],
      regenerate: false,
    },
  });
  expect(created.ok()).toBe(true);
  const job: Job = await created.json();
  await page.goto("/#job/" + job.id);
  await expect(
    page.getByRole("link", { name: "Return to song" }),
  ).toBeVisible();
  await checkImport(page);

  for (const kind of ["song", "job"]) {
    await page.goto("/#" + kind + "/" + "0".repeat(32));
    await expect(
      page
        .getByRole(kind === "song" ? "status" : "main")
        .getByText("This item is no longer in your library.", { exact: true }),
    ).toBeVisible();
    await checkImport(page);
  }
});

for (const viewport of [
  { width: 1360, height: 860 },
  { width: 1360, height: 1180 },
  { width: 820, height: 860 },
  { width: 660, height: 760 },
  { width: 600, height: 760 },
  { width: 390, height: 760 },
  { width: 320, height: 760 },
]) {
  test(`header stays in place across library, song and jobs at ${viewport.width}×${viewport.height}`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    await page.goto("/");
    await expect(page.getByText("Dusk on the Ghats")).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const header = page.getByRole("banner");
    const library = await header.boundingBox();
    const brand = page.getByRole("link", { name: "Raga Studio library" });
    const logo = await brand.boundingBox();
    await checkImport(page);

    await page.getByText("Dusk on the Ghats").click();
    await expect(
      page.getByRole("button", { name: "Play", exact: true }),
    ).toBeEnabled();
    for (const name of ["Chords", "Tab", "Live"]) {
      await page.getByRole("button", { name, exact: true }).click();
      await expect.poll(() => header.boundingBox()).toEqual(library);
      await expect.poll(() => brand.boundingBox()).toEqual(logo);
      await checkImport(page);
    }

    await page.getByRole("link", { name: "Jobs", exact: true }).click();
    await expect(
      page.getByRole("heading", { name: "Jobs", exact: true }),
    ).toBeVisible();
    await expect.poll(() => header.boundingBox()).toEqual(library);
    await checkImport(page);
    await brand.click();
    await expect(page.getByText("Dusk on the Ghats")).toBeVisible();
    await expect.poll(() => header.boundingBox()).toEqual(library);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(viewport.width);
  });
}
