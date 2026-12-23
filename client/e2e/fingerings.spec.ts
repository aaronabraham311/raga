import { expect, test } from "./fixtures";

test("saved finger choices appear in Chords, Tab and print without lookup", async ({
  page,
}) => {
  await page.route("**/api/v1/song-versions/*", async (route) => {
    const response = await route.fetch();
    const version = await response.json();
    version.performance.score.chords[0].fingers = [0, 0, 1, 2, 3, 0];
    await route.fulfill({ response, json: version });
  });
  await page.goto("/");
  await page.getByText("Dusk on the Ghats").click();
  await expect(
    page.getByRole("button", { name: "Play", exact: true }),
  ).toBeEnabled();
  const diagram = page.locator(".cue .grip");
  await expect(diagram).toHaveAccessibleName(
    "Am low to high, mute, open, fret 2 finger 1, fret 2 finger 2, fret 1 finger 3, open",
  );
  await expect(diagram.locator("title")).toHaveText(
    "Am · x02210 · Saved frets · Saved fingers",
  );
  await page.getByRole("button", { name: "Tab", exact: true }).click();
  await expect(diagram).toHaveAccessibleName(
    /fret 2 finger 1, fret 2 finger 2, fret 1 finger 3/,
  );
  await page.getByRole("button", { name: "Chords", exact: true }).click();
  await page.emulateMedia({ media: "print" });
  await expect(
    page
      .locator(".print-grips svg")
      .filter({ has: page.locator("title", { hasText: "Am · x02210" }) }),
  ).toHaveCount(2);
  await expect(page.locator(".print-grips svg").first()).toHaveAccessibleName(
    /fret 2 finger 1/,
  );
});

test("existing frets stay visible without invented finger numbers or shapes", async ({
  page,
}) => {
  await page.route("**/api/v1/song-versions/*", async (route) => {
    const response = await route.fetch();
    const version = await response.json();
    delete version.performance.score.chords[0].fingers;
    delete version.performance.score.chords[1].fingers;
    delete version.performance.score.chords[1].frets;
    await route.fulfill({ response, json: version });
  });
  await page.goto("/");
  await page.getByText("Dusk on the Ghats").click();
  await expect(
    page.getByRole("button", { name: "Play", exact: true }),
  ).toBeEnabled();
  await expect(page.locator(".cue .grip")).toHaveAccessibleName(
    "Am low to high, mute, open, fret 2, fret 2, fret 1, open",
  );
  await expect(page.locator(".cue .grip title")).toHaveText(
    "Am · x02210 · Saved frets",
  );
  await expect(page.locator("body")).not.toContainText("Finger numbers not saved");
  await page.emulateMedia({ media: "print" });
  await expect(page.locator(".print-grips")).not.toContainText(
    "Finger numbers not saved",
  );
  await page.emulateMedia({ media: "screen" });
  await page.getByRole("button", { name: /Measure 2 · C at/ }).click();
  await expect(page.getByTestId("shape")).toHaveText("C");
  await expect(page.locator(".cue")).toContainText("Shape unavailable");
  await expect(page.locator(".cue .grip")).toHaveCount(0);
});
