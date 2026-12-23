import { importer, Settings } from "@coderline/alphatab";
import { readFile } from "node:fs/promises";
import { expect, test } from "./fixtures";

for (const capo of [0, 2]) {
  test(`Live matches Tab's active and upcoming frets with capo ${capo}`, async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByText("Dusk on the Ghats").click();
    await page
      .getByLabel("Arrangement version")
      .selectOption({ index: capo ? 1 : 0 });
    await expect(
      page.getByRole("button", { name: "Play", exact: true }),
    ).toBeEnabled();
    await page.getByRole("slider", { name: "Seek" }).fill("0.5");
    await page.getByRole("button", { name: "Tab", exact: true }).click();
    await expect(page.locator(".tab-paper svg").first()).toBeVisible();
    await expect(page.locator(".beat-cursor")).toHaveAttribute("data-bar", "1");
    await page.getByRole("button", { name: "Export", exact: true }).click();
    const pending = page.waitForEvent("download");
    await page.getByRole("button", { name: "Guitar Pro", exact: true }).click();
    const download = await pending;
    const score = importer.ScoreLoader.loadScoreFromBytes(
      await readFile(await download.path()),
      new Settings(),
    );
    const staff = score.tracks[0].staves[0];
    expect(staff.capo).toBe(capo);
    const [active, upcoming] = staff.bars[0].voices[0].beats.map((beat) =>
      beat.notes.map((note) => ({ string: 7 - note.string, fret: note.fret })),
    );
    expect(active.map((note) => note.fret).sort()).toEqual([0, 2]);
    expect(upcoming.map((note) => note.fret).sort()).toEqual([1, 2]);
    await page.getByRole("button", { name: "Close", exact: true }).click();
    await page.getByRole("button", { name: "Live", exact: true }).click();
    await expect(page.locator(".stage-foot")).toContainText(
      capo ? "Capo 2 · Relative frets" : "No capo · Standard tuning",
    );
    for (const note of active) {
      await expect(
        page.getByLabel(`String ${note.string}, fret ${note.fret}`, {
          exact: true,
        }),
      ).toHaveText(String(note.fret));
    }
    for (const note of upcoming) {
      const marker = page
        .locator(".lane")
        .nth(note.string - 1)
        .locator(".note")
        .first();
      await expect(marker).toHaveText(String(note.fret));
      await expect(marker).toHaveAccessibleName(
        `Upcoming string ${note.string}, fret ${note.fret}`,
      );
    }
    await page.getByRole("slider", { name: "Seek" }).fill("1");
    for (const note of upcoming) {
      await expect(
        page.getByLabel(`String ${note.string}, fret ${note.fret}`, {
          exact: true,
        }),
      ).toHaveText(String(note.fret));
    }
    await page.getByRole("slider", { name: "Seek" }).fill("16");
    await expect(page.locator(".lane .hit, .lane .note")).toHaveCount(0);
    await expect(
      page.getByLabel("String 1, resting", { exact: true }),
    ).toBeVisible();
  });
}
