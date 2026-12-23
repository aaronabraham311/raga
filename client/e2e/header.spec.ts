import { expect, test } from "./fixtures";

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

    await page.getByText("Dusk on the Ghats").click();
    await expect(
      page.getByRole("button", { name: "Play", exact: true }),
    ).toBeEnabled();
    for (const name of ["Chords", "Tab", "Live"]) {
      await page.getByRole("button", { name, exact: true }).click();
      await expect.poll(() => header.boundingBox()).toEqual(library);
      await expect.poll(() => brand.boundingBox()).toEqual(logo);
    }

    await page.getByRole("link", { name: "Jobs", exact: true }).click();
    await expect(
      page.getByRole("heading", { name: "Jobs", exact: true }),
    ).toBeVisible();
    await expect.poll(() => header.boundingBox()).toEqual(library);
    await brand.click();
    await expect(page.getByText("Dusk on the Ghats")).toBeVisible();
    await expect.poll(() => header.boundingBox()).toEqual(library);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(viewport.width);
  });
}
