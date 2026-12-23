import { createHash } from "node:crypto";
import { execFileSync, spawn, spawnSync } from "node:child_process";
import {
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  writeFileSync,
} from "node:fs";
import { createServer } from "node:net";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { chromium, expect } from "@playwright/test";
import {
  captureAudio,
  installCapture,
  practice,
  validGenerationForm,
} from "./browser.mjs";
import {
  budgetAmount,
  freshDirectory,
  regularFile,
  requireRehearsal,
  sourceIdentity,
  syntheticWav,
} from "./preflight.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const sha = (path) =>
  createHash("sha256").update(readFileSync(path)).digest("hex");

function requestIdentities(output, jobId) {
  const folder = join(output, "library", "jobs", jobId, "attempt", "requests");
  return readdirSync(folder)
    .sort()
    .map((name) => [name, sha(join(folder, name))]);
}

async function freePort() {
  const server = createServer();
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const port = server.address().port;
  await new Promise((resolve) => server.close(resolve));
  return port;
}

async function preflight() {
  const { values } = parseArgs({
    options: {
      output: { type: "string" },
      mode: { type: "string", default: "offline" },
      budget: { type: "string" },
      audio: { type: "string" },
      "generation-config": { type: "string" },
      rehearsal: { type: "string" },
      "approve-live": { type: "boolean", default: false },
      check: { type: "boolean", default: false },
      ffmpeg: { type: "string", default: "ffmpeg" },
      help: { type: "boolean", default: false },
    },
  });
  if (values.help) {
    console.log(
      "npm run record:studio -- --output /tmp/new-proof [--check] [--ffmpeg PATH]\nDefault: offline synthetic rehearsal. Live: --mode live --audio FILE --generation-config JSON --budget DOLLARS --rehearsal verification.json --approve-live\nBuild first with npm run build. Live flags require separate user authorization. Output must be new and outside Git. No provider retries are performed.",
    );
    return;
  }
  const budget = budgetAmount(values.budget ?? "1.00");
  if (!values.output)
    throw new Error("Supply --output with a new directory outside Git");
  const output = freshDirectory(values.output);
  if (!["offline", "live"].includes(values.mode))
    throw new Error("Mode must be offline or live");
  const source = sourceIdentity(root);
  let audio, configuration;
  if (values.mode === "live") {
    if (
      !values["approve-live"] ||
      !values.budget ||
      !values.audio ||
      !values["generation-config"] ||
      !values.rehearsal
    )
      throw new Error(
        "Live mode requires explicit approval, budget, audio, generation configuration and a successful offline rehearsal",
      );
    requireRehearsal(
      JSON.parse(readFileSync(regularFile(values.rehearsal, 1024 ** 2))),
      source,
    );
    audio = regularFile(values.audio, 256 * 1024 ** 2);
    if (!/\.(wav|mp3)$/i.test(audio))
      throw new Error("Use a WAV or MP3 recording");
    configuration = regularFile(values["generation-config"], 16384);
    if (!process.env.OPENROUTER_API_KEY)
      throw new Error("Set OPENROUTER_API_KEY in the controller environment");
  } else if (
    values.audio ||
    values["generation-config"] ||
    values["approve-live"]
  ) {
    throw new Error(
      "Offline rehearsal uses only synthetic audio and fixture models",
    );
  }
  const python = join(root, ".venv", "bin", "python");
  if (!existsSync(python))
    throw new Error("Install locked Python dependencies with uv sync --locked");
  if (!existsSync(join(root, "client", "out", "index.html")))
    throw new Error(
      "Build the client first with npm --prefix client run build",
    );
  execFileSync(values.ffmpeg, ["-version"], { stdio: "pipe" });
  const browser = await chromium.launch();
  await browser.close();
  return {
    output,
    mode: values.mode,
    budget,
    audio,
    configuration,
    python,
    source,
    ffmpeg: values.ffmpeg,
    check: values.check,
  };
}

async function record(options) {
  const { output, mode, python } = options;
  mkdirSync(output, { recursive: true, mode: 0o700 });
  const report = {
    schema_version: 1,
    mode,
    source: options.source,
    status: "running",
    checks: {},
    artifacts: {},
    timeline: [],
    substitutions:
      mode === "offline" ? ["OpenRouter transport", "Modal studio"] : [],
    model_budget_usd: Number(options.budget),
  };
  const started = Date.now();
  let recordingStarted = started,
    child,
    context,
    browser,
    page,
    video,
    audioOffset,
    logs = "";
  const save = () =>
    writeFileSync(
      join(output, "verification.json"),
      JSON.stringify(report, null, 2),
    );
  const mark = (event, data = {}) => {
    const row = { seconds: (Date.now() - started) / 1000, event, ...data };
    report.timeline.push(row);
    save();
    console.log(JSON.stringify(row));
  };
  const port = await freePort(),
    url = `http://127.0.0.1:${port}/`;
  report.server_url = url;
  writeFileSync(join(output, "server.log"), "");
  const args =
    mode === "offline"
      ? [
          "-m",
          "scripts.studio_browser",
          "--data-dir",
          output,
          "--empty",
          "--port",
          String(port),
        ]
      : [
          "-m",
          "studio",
          "--data-dir",
          join(output, "library"),
          "serve",
          "--web",
          "--allow-imports",
          "--port",
          String(port),
          "--generation-config",
          options.configuration,
        ];
  const environment = { ...process.env, PYTHONUNBUFFERED: "1" };
  if (mode === "offline")
    for (const key of Object.keys(environment)) {
      if (/OPENROUTER|MODAL|LANGFUSE/.test(key)) delete environment[key];
    }
  const launch = async () => {
    child = spawn(python, args, { cwd: root, env: environment });
    child.once("error", (error) =>
      mark("server_start_error", { message: error.message }),
    );
    for (const stream of [child.stdout, child.stderr])
      stream.on("data", (data) => {
        logs += data;
        writeFileSync(join(output, "server.log"), logs);
      });
    report.server_pid = child.pid;
    mark("server_started");
    for (let i = 0; i < 150; i++) {
      if (child.exitCode !== null)
        throw new Error("Owned server exited; inspect server.log");
      try {
        const response = await fetch(url + "api/v1/capabilities", {
          signal: AbortSignal.timeout(1000),
        });
        report.last_readiness_status = response.status;
        if (
          response.ok &&
          existsSync(join(output, "library", "library.sqlite3"))
        ) {
          delete report.last_readiness_error;
          return await response.json();
        }
      } catch (error) {
        report.last_readiness_error = error.message;
      }
      await pause(200);
    }
    throw new Error(
      `Owned local server did not become ready: ${report.last_readiness_status ?? report.last_readiness_error}`,
    );
  };
  const stop = async () => {
    if (!child || child.exitCode !== null) return;
    child.kill("SIGINT");
    for (let i = 0; i < 150; i++) {
      if (child.exitCode !== null) {
        mark("server_stopped");
        return;
      }
      await pause(100);
    }
    report.server_left_running = true;
    child.unref();
    child.stdout.destroy();
    child.stderr.destroy();
    throw new Error(
      "Server is still finishing cancellation/cleanup; retained owned PID in report, no force-kill",
    );
  };
  save();
  try {
    browser = await chromium.launch();
    const size = { width: 1360, height: 900 };
    context = await browser.newContext({
      viewport: size,
      recordVideo: { dir: output, size },
    });
    page = await context.newPage();
    video = page.video();
    recordingStarted = Date.now();
    page.setDefaultTimeout(15000);
    const label =
      mode === "offline"
        ? "OFFLINE REHEARSAL - synthetic music; provider and Modal substituted"
        : "LIVE GENERATION - remote provider and Modal; no automatic retries";
    await installCapture(page, label);
    page.on("pageerror", (error) =>
      mark("browser_error", { message: error.message }),
    );
    page.on("request", (request) => {
      if (request.method() === "POST")
        mark("browser_post", { path: new URL(request.url()).pathname });
    });
    await page.route("**/*", (route) =>
      new URL(route.request().url()).origin === url.slice(0, -1)
        ? route.continue()
        : route.abort(),
    );
    await page.setContent(
      "<body style='background:#101918;color:#dbe9e2;font:20px monospace;padding:40px'><h1></h1><pre style='white-space:pre-wrap'></pre></body>",
    );
    await page
      .locator("h1")
      .evaluate((el, text) => (el.textContent = text), label);
    await page
      .locator("pre")
      .evaluate(
        (el, command) => (el.textContent = command),
        JSON.stringify([python, ...args]),
      );
    const capabilities = await launch();
    if (
      !capabilities.models.length ||
      (mode === "offline" &&
        capabilities.models[0].model_id !== "fixture/acoustic")
    )
      throw new Error(
        "Server capabilities do not match the requested recording mode",
      );
    report.model = capabilities.models[0];
    await page.waitForTimeout(800);
    await page.goto(url);
    await expect(page.getByText("Start your repertoire")).toBeVisible();
    mark("empty_library");
    let audio = options.audio;
    if (!audio) {
      audio = join(output, "Offline recording study.wav");
      writeFileSync(audio, syntheticWav());
    }
    report.input_sha256 = sha(audio);
    await page
      .getByRole("button", { name: "Import song", exact: true })
      .click();
    await page.getByLabel("Recording", { exact: true }).setInputFiles(audio);
    await page
      .getByLabel("Song title", { exact: true })
      .fill(
        mode === "offline" ? "Offline recording study" : "Live recording study",
      );
    await page
      .getByRole("button", { name: "Save to library", exact: true })
      .click();
    await page
      .getByRole("button", { name: "New arrangement", exact: true })
      .click();
    await validGenerationForm(page, options.budget);
    mark("form_preflight_passed");
    const pending = page.waitForResponse(
      (response) =>
        response.request().method() === "POST" &&
        response.url().endsWith("/jobs"),
    );
    await page
      .getByRole("button", { name: "Generate arrangement", exact: true })
      .click();
    const response = await pending;
    if (!response.ok())
      throw new Error(`Job submission returned HTTP ${response.status()}`);
    const initial = await response.json();
    report.job_id = initial.id;
    mark("job_submitted");
    let job;
    for (let i = 0; i < (mode === "offline" ? 60 : 2100); i++) {
      job = await page.request
        .get(url + "api/v1/jobs/" + initial.id)
        .then((r) => r.json());
      if (!["queued", "running"].includes(job.status)) break;
      await pause(1000);
    }
    report.job = job;
    mark("job_terminal", { status: job.status });
    if (job.status !== "completed")
      throw new Error(`Generation ended ${job.status}; no retry performed`);
    await page
      .getByRole("link", { name: "Open arrangement", exact: true })
      .click();
    const resultURL = page.url();
    const versionURL = url + "api/v1/song-versions/" + job.song_version_id;
    const version = await page.request.get(versionURL).then((r) => r.json());
    report.checks.accepted_version = true;
    audioOffset = await practice(page, output, mark, recordingStarted);
    const saved = Buffer.from(
      await page.request
        .get(url.slice(0, -1) + version.artifacts.guitar)
        .then((r) => r.body()),
    );
    if (!saved.equals(readFileSync(join(output, "download-guitar.wav"))))
      throw new Error("Downloaded guitar differs from saved artifact");
    report.checks.download_matches_saved = true;
    const postCount = report.timeline.filter(
      (entry) => entry.event === "browser_post",
    ).length;
    const requestsBeforeRestart = requestIdentities(output, job.id);
    await stop();
    await launch();
    await page.goto(resultURL);
    await expect(
      page.getByRole("button", { name: "Play", exact: true }),
    ).toBeEnabled();
    const reopened = await page.request.get(versionURL).then((r) => r.json());
    if (
      JSON.stringify(reopened) !== JSON.stringify(version) ||
      report.timeline.filter((entry) => entry.event === "browser_post")
        .length !== postCount ||
      JSON.stringify(requestIdentities(output, job.id)) !==
        JSON.stringify(requestsBeforeRestart)
    )
      throw new Error(
        "Restart changed the saved version or dispatched new browser work",
      );
    report.checks.reopened_after_restart = true;
    report.checks.no_extra_requests_after_restart = true;
    mark("reopened_after_restart");
    await page.screenshot({ path: join(output, "result.png") });
    await page.waitForTimeout(1000);
    if (sourceIdentity(root).source_sha256 !== options.source.source_sha256)
      throw new Error("Source changed during recording");
    report.status = "passed";
  } catch (error) {
    report.status = "failed";
    report.error = error.message;
    mark("failure", { message: error.message });
    if (page)
      await page
        .screenshot({ path: join(output, "failure.png") })
        .catch(() => {});
  } finally {
    try {
      await stop();
    } catch (error) {
      report.status = "failed";
      report.cleanup_error = error.message;
    }
    if (page && audioOffset === undefined) {
      try {
        audioOffset = await captureAudio(page, output, recordingStarted);
      } catch {}
    }
    await context?.close();
    if (video) {
      await video.saveAs(join(output, "raw.webm"));
      report.artifacts.raw_video = "raw.webm";
    }
    await browser?.close();
    if (existsSync(join(output, "raw.webm"))) {
      const mux = ["-loglevel", "error", "-y", "-i", join(output, "raw.webm")];
      if (audioOffset !== undefined)
        mux.push(
          "-i",
          join(output, "audio.webm"),
          "-filter_complex",
          `[1:a]adelay=${Math.max(0, Math.round(audioOffset * 1000))}:all=1,apad[a]`,
          "-map",
          "0:v",
          "-map",
          "[a]",
          "-c:a",
          "aac",
          "-shortest",
        );
      mux.push(
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "22",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        join(output, "walkthrough.mp4"),
      );
      try {
        execFileSync(options.ffmpeg, mux, { stdio: "pipe" });
        report.artifacts.video = "walkthrough.mp4";
        if (audioOffset !== undefined) {
          const result = spawnSync(
            options.ffmpeg,
            [
              "-hide_banner",
              "-i",
              join(output, "walkthrough.mp4"),
              "-af",
              "volumedetect",
              "-f",
              "null",
              "-",
            ],
            { encoding: "utf8" },
          );
          const level = result.stderr?.match(/max_volume: ([^ ]+) dB/);
          if (
            result.status !== 0 ||
            !level ||
            !Number.isFinite(Number(level[1]))
          )
            throw new Error("Recorded browser audio is missing or silent");
          report.checks.browser_audio_captured = true;
          report.audio_peak_db = Number(level[1]);
        }
      } catch (error) {
        report.status = "failed";
        report.media_error = error.message.slice(0, 500);
      }
    }
    save();
  }
  console.log(
    JSON.stringify({
      status: report.status,
      report: join(output, "verification.json"),
    }),
  );
  if (report.status !== "passed") process.exitCode = 1;
}

try {
  const options = await preflight();
  if (options?.check)
    console.log(
      JSON.stringify({
        status: "preflight_passed",
        mode: options.mode,
        source: options.source,
      }),
    );
  else if (options) await record(options);
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
