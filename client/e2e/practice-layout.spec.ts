import { expect, test } from "./fixtures";

test("practice views fill the available height without hiding playback controls", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByText("Dusk on the Ghats").click();
  const play = page.getByRole("button", { name: "Play", exact: true });
  await expect(play).toBeEnabled();

  for (const [name, selector] of [
    ["Chords", ".chord-sheet"],
    ["Tab", ".tab-panel"],
    ["Live", ".stage > .wrap > .lanes"],
  ]) {
    await page.setViewportSize({ width: 1360, height: 860 });
    await page.getByRole("button", { name, exact: true }).click();
    const panel = page.locator(selector);
    await expect(panel).toBeVisible();
    const height = async () => (await panel.boundingBox())!.height;
    const laneHeight = async () =>
      (await page.locator(".lane").first().boundingBox())!.height;
    const initial = await height();
    const initialLane = name === "Live" ? await laneHeight() : 0;
    await expect(play).toBeInViewport({ ratio: 1 });

    await page.setViewportSize({ width: 1360, height: 1180 });
    await expect.poll(height).toBeGreaterThan(initial + 100);
    if (name === "Live")
      await expect.poll(laneHeight).toBeGreaterThan(initialLane + 16);
    await expect
      .poll(async () => {
        const deck = (await page.locator(".deck").boundingBox())!;
        return Math.abs(1180 - deck.y - deck.height);
      })
      .toBeLessThan(4);
    await expect(play).toBeInViewport({ ratio: 1 });

    await page.setViewportSize({ width: 390, height: 760 });
    await expect(panel).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(390);
    await play.scrollIntoViewIfNeeded();
    await expect(play).toBeInViewport({ ratio: 1 });
    await page.getByRole("slider", { name: "Seek" }).fill("3");
    await expect(page.getByTestId("measure-position")).toHaveText(
      "Measure 2 of 8 · 4/4",
    );
  }
});
