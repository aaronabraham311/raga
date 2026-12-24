import { expect, test as base, type TestInfo } from "@playwright/test";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { constants, cp, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";

export { expect };
export type { Page } from "@playwright/test";

async function runDemo(
  directory: string,
  test?: { use: (url: string) => Promise<void>; info: TestInfo },
) {
  const server = spawn(
    resolve(__dirname, "../../.venv/bin/python"),
    [
      "-m",
      "studio",
      "--data-dir",
      directory,
      "demo",
      "--port",
      "0",
      ...(test ? ["--empty"] : []),
    ],
    {
      cwd: resolve(__dirname, "../.."),
      stdio: ["ignore", "pipe", "pipe"],
      env: {
        ...process.env,
        OPENBLAS_NUM_THREADS: "1",
        OMP_NUM_THREADS: "1",
      },
    },
  );
  let logs = "";
  server.stderr.on("data", (data: Buffer) => (logs += data.toString()));
  try {
    const url = await new Promise<string>((resolve, reject) => {
      const timeout = setTimeout(
        () => reject(new Error("Demo URL was not announced:\n" + logs)),
        test ? 25000 : 50000,
      );
      server.once("error", reject);
      server.once("close", () => clearTimeout(timeout));
      server.once("exit", () =>
        reject(new Error("Fixture server exited:\n" + logs)),
      );
      createInterface({ input: server.stdout }).on("line", (line) => {
        logs += line + "\n";
        const match = line.match(
          /^RAGA_FIXTURE_URL=(http:\/\/127\.0\.0\.1:\d+)$/,
        );
        if (match) {
          clearTimeout(timeout);
          resolve(match[1]);
        }
      });
    });
    await expect
      .poll(async () => {
        try {
          return (await fetch(url + "/api/v1/capabilities")).status;
        } catch {
          return 0;
        }
      })
      .toBe(200);
    await test?.use(url);
  } finally {
    if (
      server.pid !== undefined &&
      server.exitCode === null &&
      server.signalCode === null
    ) {
      const exited = once(server, "exit");
      server.kill("SIGTERM");
      const force = setTimeout(() => server.kill("SIGKILL"), 6000);
      try {
        await exited;
      } finally {
        clearTimeout(force);
      }
    }
    await test?.info.attach("fixture-server.log", {
      body: logs,
      contentType: "text/plain",
    });
  }
  if (!test && server.exitCode !== 0 && server.signalCode !== "SIGTERM")
    throw new Error("Demo seed did not shut down cleanly:\n" + logs);
}

export const test = base.extend<{}, { seededDemo: string }>({
  seededDemo: [
    async ({}, use) => {
      const directory = await mkdtemp(join(tmpdir(), "raga-seed-"));
      try {
        await runDemo(directory);
        await use(directory);
      } finally {
        await rm(directory, { recursive: true, force: true });
      }
    },
    { scope: "worker", timeout: 60000 },
  ],
  baseURL: [
    async ({ seededDemo }, use, info) => {
      const directory = await mkdtemp(join(tmpdir(), "raga-test-"));
      try {
        await cp(seededDemo, directory, {
          recursive: true,
          mode: constants.COPYFILE_FICLONE,
        });
        await runDemo(directory, { use, info });
      } finally {
        await rm(directory, { recursive: true, force: true });
      }
    },
    { scope: "test", timeout: 30000 },
  ],
});
