import { expect, test as base } from "@playwright/test";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { resolve } from "node:path";

export { expect };
export type { Page } from "@playwright/test";

export const test = base.extend({
  baseURL: [
    async ({}, use, testInfo) => {
      const server = spawn(
        resolve(__dirname, "../../.venv/bin/python"),
        ["-m", "studio", "demo", "--port", "0"],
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
      let startupError: Error | undefined;
      server.on("error", (error) => (startupError = error));
      server.stdout.on("data", (data: Buffer) => (logs += data.toString()));
      server.stderr.on("data", (data: Buffer) => (logs += data.toString()));
      try {
        await expect
          .poll(
            () => {
              if (startupError) throw startupError;
              if (server.exitCode !== null || server.signalCode !== null)
                throw new Error("Fixture server exited:\n" + logs);
              return logs.match(
                /RAGA_FIXTURE_URL=(http:\/\/127\.0\.0\.1:\d+)/,
              )?.[1];
            },
            { timeout: 25000 },
          )
          .toBeTruthy();
        const url = logs.match(
          /RAGA_FIXTURE_URL=(http:\/\/127\.0\.0\.1:\d+)/,
        )![1];
        await expect
          .poll(async () => {
            try {
              return (await fetch(url + "/api/v1/capabilities")).status;
            } catch {
              return 0;
            }
          })
          .toBe(200);
        await use(url);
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
        await testInfo.attach("fixture-server.log", {
          body: logs,
          contentType: "text/plain",
        });
      }
    },
    { scope: "test", timeout: 30000 },
  ],
});
