import { expect, test, type Page } from "@playwright/test";

const seek = (page: Page) => page.getByRole("slider", { name: "Seek" });
const button = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true });

async function openSong(page: Page) {
  await page.goto("/");
  await page.getByText("Dusk on the Ghats").click();
  await expect(button(page, "Play")).toBeEnabled();
}

async function point(page: Page, seconds: number) {
  const box = (await seek(page).boundingBox())!;
  return { x: box.x + (seconds / 16) * box.width, y: box.y + box.height / 2 };
}

async function drag(page: Page, start: number, end: number) {
  const from = await point(page, start),
    to = await point(page, end);
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(to.x, to.y, { steps: 12 });
}

test("drag previews and applies a loop, preserves pause and allows precise editing", async ({
  page,
}) => {
  await openSong(page);
  await drag(page, 4, 7);
  await expect(page.locator(".loop-preview")).toBeVisible();
  await expect(button(page, "Loop")).toHaveAttribute("aria-pressed", "false");
  expect(Number(await seek(page).inputValue())).toBe(0);
  await page.mouse.up();
  await expect(button(page, "Loop on")).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(".wave")).toHaveCSS("outline-style", "none");
  await expect(button(page, "Play")).toBeVisible();
  expect(Number(await seek(page).inputValue())).toBeCloseTo(4, 1);
  await button(page, "Loop on").click();
  expect(
    Number(await page.getByLabel("Start", { exact: true }).inputValue()),
  ).toBeCloseTo(4, 1);
  expect(
    Number(await page.getByLabel("End", { exact: true }).inputValue()),
  ).toBeCloseTo(7, 1);
  await page.getByLabel("End", { exact: true }).fill("6.5");
  await button(page, "Apply loop").click();
  await expect(page.getByRole("status")).toContainText("0:06.50");
  await drag(page, 8, 6);
  await page.mouse.up();
  expect(Number(await seek(page).inputValue())).toBeCloseTo(6, 1);
  const outside = await point(page, 2);
  await page.mouse.click(outside.x, outside.y);
  await expect(button(page, "Loop")).toHaveAttribute("aria-pressed", "false");
  expect(Number(await seek(page).inputValue())).toBeCloseTo(2, 1);
  await seek(page).press("ArrowRight");
  await expect(page.locator(".wave")).toHaveCSS("outline-style", "solid");
  expect(Number(await seek(page).inputValue())).toBeGreaterThan(2.1);
});

test("drag while playing wraps both tracks, and selection cancellation preserves the loop", async ({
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
  await openSong(page);
  await button(page, "Play").click();
  await drag(page, 1, 1.8);
  await page.mouse.up();
  await expect(button(page, "Pause")).toBeVisible();
  await expect
    .poll(() => seek(page).inputValue().then(Number))
    .toBeGreaterThan(1.6);
  await expect
    .poll(() => seek(page).inputValue().then(Number))
    .toBeLessThan(1.25);
  const state = await page.evaluate(() => {
    const { media } = window as unknown as { media: HTMLMediaElement[] };
    const audio = media.at(-1)!;
    return { count: media.length, duration: audio.duration, loop: audio.loop };
  });
  expect(state.count).toBe(1);
  expect(state.duration).toBeCloseTo(0.8, 1);
  expect(state.loop).toBe(true);
  await button(page, "Pause").click();
  const original = await page.getByRole("status").textContent();
  const paused = await seek(page).inputValue();
  await drag(page, 5, 8);
  await page.keyboard.press("Escape");
  await page.mouse.up();
  await expect(page.locator(".loop-preview")).toHaveCount(0);
  expect(await page.getByRole("status").textContent()).toBe(original);
  expect(await seek(page).inputValue()).toBe(paused);
  await drag(page, 5, 8);
  await seek(page).dispatchEvent("pointercancel", { pointerId: 1 });
  await page.mouse.up();
  expect(await page.getByRole("status").textContent()).toBe(original);
  expect(await seek(page).inputValue()).toBe(paused);
  await button(page, "Loop on").click();
  await button(page, "Turn off loop").click();
  await expect(button(page, "Loop")).toHaveAttribute("aria-pressed", "false");
});

test("captured selection clamps to song boundaries and a tiny drag keeps the existing loop", async ({
  page,
}) => {
  await openSong(page);
  await drag(page, 4, 7);
  const box = (await seek(page).boundingBox())!;
  await page.mouse.move(box.x + box.width + 40, box.y + box.height / 2);
  await page.mouse.up();
  await button(page, "Loop on").click();
  expect(
    Number(await page.getByLabel("End", { exact: true }).inputValue()),
  ).toBe(16);
  await page.keyboard.press("Escape");
  const original = await page.getByRole("status").textContent();
  const from = await point(page, 8);
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(from.x + 20, from.y);
  await page.mouse.move(from.x + 1, from.y);
  await page.mouse.up();
  expect(await page.getByRole("status").textContent()).toBe(original);
});

test("a horizontal touch selection on a narrow player applies a loop; vertical scrolling cancels it", async ({
  browser,
}) => {
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
  });
  const page = await context.newPage();
  await openSong(page);
  await seek(page).scrollIntoViewIfNeeded();
  const cdp = await context.newCDPSession(page);
  async function touch(
    type: "touchStart" | "touchMove" | "touchEnd",
    x: number,
    y: number,
  ) {
    await cdp.send("Input.dispatchTouchEvent", {
      type,
      touchPoints: type === "touchEnd" ? [] : [{ x, y }],
    });
  }
  const from = await point(page, 3),
    to = await point(page, 10);
  await touch("touchStart", from.x, from.y);
  for (let i = 1; i <= 10; i++)
    await touch("touchMove", from.x + ((to.x - from.x) * i) / 10, from.y);
  await touch("touchEnd", to.x, to.y);
  await expect(button(page, "Loop on")).toHaveAttribute("aria-pressed", "true");
  await expect(button(page, "Play")).toBeVisible();
  const original = await page.getByRole("status").textContent();
  await touch("touchStart", from.x, from.y);
  await touch("touchMove", from.x, from.y - 80);
  await touch("touchEnd", from.x, from.y - 80);
  expect(await page.getByRole("status").textContent()).toBe(original);
  await expect(page.locator(".loop-preview")).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
  await context.close();
});
