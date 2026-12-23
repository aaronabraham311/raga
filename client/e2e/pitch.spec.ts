import { expect, test, type Page } from "@playwright/test";

function tone(frequency: number) {
  const rate = 22050,
    frames = rate * 16;
  const wav = Buffer.alloc(44 + frames * 2);
  wav.write("RIFF");
  wav.writeUInt32LE(wav.length - 8, 4);
  wav.write("WAVEfmt ", 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);
  wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(rate, 24);
  wav.writeUInt32LE(rate * 2, 28);
  wav.writeUInt16LE(2, 32);
  wav.writeUInt16LE(16, 34);
  wav.write("data", 36);
  wav.writeUInt32LE(frames * 2, 40);
  for (let i = 0; i < frames; i++)
    wav.writeInt16LE(
      Math.round(8000 * Math.sin((2 * Math.PI * frequency * i) / rate)),
      44 + i * 2,
    );
  return wav;
}

async function frequencies(page: Page) {
  return page.evaluate(() => {
    const { probes } = window as unknown as { probes: AnalyserNode[] };
    return probes.map((probe) => {
      const bins = new Float32Array(probe.frequencyBinCount);
      probe.getFloatFrequencyData(bins);
      let peak = 1;
      for (let i = 2; i < bins.length; i++) if (bins[i] > bins[peak]) peak = i;
      return (peak * probe.context.sampleRate) / probe.fftSize;
    });
  });
}

async function expectPitch(page: Page, expected = [440, 660]) {
  await expect
    .poll(async () =>
      (await frequencies(page)).map((hz, i) => Math.abs(hz - expected[i]) < 2),
    )
    .toEqual([true, true]);
}

test("real source and guitar output keep their pitches at every speed, after seeking and looping", async ({
  page,
}) => {
  await page.addInitScript(() => {
    const split = AudioContext.prototype.createChannelSplitter;
    const create = AudioContext.prototype.createMediaElementSource;
    const probes: AnalyserNode[] = [],
      media: HTMLMediaElement[] = [];
    Object.assign(window, { probes, media });
    AudioContext.prototype.createChannelSplitter = function (channels) {
      const node = split.call(this, channels);
      for (let i = 0; i < 2; i++) {
        const probe = this.createAnalyser();
        probe.fftSize = 32768;
        probe.smoothingTimeConstant = 0;
        node.connect(probe, i);
        probes.push(probe);
      }
      return node;
    };
    AudioContext.prototype.createMediaElementSource = function (element) {
      media.push(element);
      return create.call(this, element);
    };
  });
  await page.route(/\/artifacts\/(source|guitar)$/, (route) =>
    route.fulfill({
      contentType: "audio/wav",
      body: tone(route.request().url().endsWith("source") ? 440 : 660),
    }),
  );
  await page.goto("/");
  await page.getByText("Dusk on the Ghats").click();
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await expectPitch(page);
  for (const speed of [0.5, 0.75, 0.9, 1]) {
    await page.getByLabel("Playback speed").selectOption(String(speed));
    await page.getByRole("slider", { name: "Seek" }).fill("2");
    const delta = await page.evaluate(async () => {
      const { media } = window as unknown as { media: HTMLMediaElement[] };
      const audio = media[0];
      await new Promise((resolve) => setTimeout(resolve, 300));
      const before = audio.currentTime,
        time = performance.now();
      await new Promise((resolve) => setTimeout(resolve, 1100));
      return (audio.currentTime - before) / ((performance.now() - time) / 1000);
    });
    expect(delta).toBeCloseTo(speed, 1);
    await expectPitch(page);
  }
  await page.getByRole("button", { name: "Loop", exact: true }).click();
  await page.getByLabel("Start", { exact: true }).fill("1.25");
  await page.getByLabel("End", { exact: true }).fill("3.25");
  await page.getByRole("button", { name: "Apply loop" }).click();
  await page.getByLabel("Playback speed").selectOption("0.5");
  await expectPitch(page);
  const seek = page.getByRole("slider", { name: "Seek" });
  await expect
    .poll(() => seek.inputValue().then(Number), { intervals: [100] })
    .toBeGreaterThan(2.9);
  await expect
    .poll(() => seek.inputValue().then(Number), { intervals: [100] })
    .toBeLessThan(1.8);
  await expectPitch(page);
  await page.getByRole("button", { name: "Pause", exact: true }).click();
  const paused = Number(await seek.inputValue());
  await page.getByLabel("Playback speed").selectOption("0.75");
  expect(Number(await seek.inputValue())).toBe(paused);
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await expectPitch(page);
  await seek.fill("7");
  await expect(
    page.getByRole("button", { name: "Loop", exact: true }),
  ).toHaveAttribute("aria-pressed", "false");
  await expectPitch(page);
  await page.getByLabel("Playback speed").selectOption("0.5");
  await page.evaluate(() => {
    const { media } = window as unknown as { media: HTMLMediaElement[] };
    media[0].preservesPitch = false;
  });
  await expectPitch(page, [220, 330]);
  await page.evaluate(() => {
    const { media } = window as unknown as { media: HTMLMediaElement[] };
    media[0].preservesPitch = true;
  });
  await expectPitch(page);
});

test("a rejected playback request can be retried", async ({ page }) => {
  await page.addInitScript(() => {
    const play = HTMLMediaElement.prototype.play;
    let reject = true;
    HTMLMediaElement.prototype.play = function () {
      if (reject) {
        reject = false;
        return Promise.reject(
          new DOMException("Playback blocked", "NotAllowedError"),
        );
      }
      return play.call(this);
    };
  });
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await page.getByText("Dusk on the Ghats").click();
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await expect(
    page.getByRole("alert").filter({ hasText: "Could not play both tracks" }),
  ).toContainText("Could not play both tracks");
  await page.getByRole("button", { name: "Try again" }).click();
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await expect
    .poll(() =>
      page.getByRole("slider", { name: "Seek" }).inputValue().then(Number),
    )
    .toBeGreaterThan(0.3);
  expect(errors).toEqual([]);
});
