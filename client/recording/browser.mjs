import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect } from "@playwright/test";

export async function installCapture(page, label) {
  await page.addInitScript((text) => {
    window.addEventListener("DOMContentLoaded", () => {
      const banner = document.createElement("div");
      banner.textContent = text;
      banner.style.cssText =
        "position:fixed;top:0;left:0;right:0;z-index:2147483647;background:#161b19;color:white;font:14px sans-serif;padding:5px 12px;pointer-events:none";
      document.body.append(banner);
    });
    const connect = GainNode.prototype.connect;
    GainNode.prototype.connect = function (destination, ...args) {
      if (destination === this.context.destination) {
        if (!window.proofTap) {
          window.proofTap = this.context.createMediaStreamDestination();
          window.proofRecorder = new MediaRecorder(window.proofTap.stream);
          const chunks = [];
          window.proofRecorder.ondataavailable = (event) =>
            chunks.push(event.data);
          window.proofAudioDone = new Promise((resolve) => {
            window.proofRecorder.onstop = () => {
              const reader = new FileReader();
              reader.onload = () => resolve(reader.result.split(",")[1]);
              reader.readAsDataURL(new Blob(chunks));
            };
          });
          window.proofAudioAt = Date.now();
          window.proofRecorder.start();
        }
        connect.call(this, window.proofTap);
      }
      return connect.call(this, destination, ...args);
    };
  }, label);
}

export async function validGenerationForm(page, budget) {
  const input = page.getByLabel("Model budget (USD)", { exact: true });
  await input.fill(budget);
  await page.getByRole("checkbox").check();
  if (!(await input.evaluate((element) => element.form.checkValidity())))
    throw new Error("Generation form preflight failed; no job was submitted");
}

export async function captureAudio(page, output, recordingStarted) {
  const audio = await page.evaluate(async () => {
    if (!window.proofRecorder)
      throw new Error("Browser audio capture did not start");
    window.proofRecorder.stop();
    return { at: window.proofAudioAt, base64: await window.proofAudioDone };
  });
  writeFileSync(
    join(output, "audio.webm"),
    Buffer.from(audio.base64, "base64"),
  );
  return (audio.at - recordingStarted) / 1000;
}

export async function practice(page, output, mark, recordingStarted) {
  const button = (name) => page.getByRole("button", { name, exact: true });
  const seek = page.getByRole("slider", { name: "Seek", exact: true });
  await expect(button("Play")).toBeEnabled();
  const duration = Number(await seek.getAttribute("max"));
  if (!(duration >= 1))
    throw new Error("Recording is too short for the practice checks");
  const start = Math.min(4, duration / 4),
    end = Math.min(start + 6, duration * 0.8);
  await button("Guide").click();
  await page.waitForTimeout(1000);
  await button("Close").click();
  await seek.fill(String(start));
  await button("Loop").click();
  await page.getByLabel("Start", { exact: true }).fill(start.toFixed(2));
  await page.getByLabel("End", { exact: true }).fill(end.toFixed(2));
  await button("Apply loop").click();
  await button("Play").click();
  mark("playback_started");
  await expect
    .poll(() => seek.inputValue().then(Number))
    .toBeGreaterThan(start + 0.1);
  await page.waitForTimeout(3000);
  await page.getByLabel("Source", { exact: true }).fill("0");
  await page.waitForTimeout(3000);
  await button("Pause").click();
  const offset = await captureAudio(page, output, recordingStarted);
  await page.getByLabel("Source", { exact: true }).fill("60");
  await button("Export").click();
  const pending = page.waitForEvent("download");
  await page.getByRole("link", { name: "Guitar WAV", exact: true }).click();
  const download = await pending;
  await download.saveAs(join(output, "download-guitar.wav"));
  await button("Close").click();
  mark("practice_and_export_checked");
  return offset;
}
