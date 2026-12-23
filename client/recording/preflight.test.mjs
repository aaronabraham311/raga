import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import {
  existsSync,
  mkdtempSync,
  mkdirSync,
  rmSync,
  symlinkSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  budgetAmount,
  freshDirectory,
  requireRehearsal,
} from "./preflight.mjs";

test("reject fractional cents before any server or paid request starts", () => {
  for (const value of [
    "4.860568",
    "NaN",
    "Infinity",
    "1e3",
    "0",
    "-1",
    "",
    "0.001",
  ])
    assert.throws(() => budgetAmount(value));
  assert.equal(budgetAmount("4.86"), "4.86");
  assert.equal(budgetAmount("1"), "1.00");
});

test("preserve existing proof and reject Git-contained or symlinked output", () => {
  const root = mkdtempSync(join(tmpdir(), "raga-record-preflight-"));
  try {
    const repo = join(root, "repo");
    mkdirSync(repo);
    mkdirSync(join(repo, ".git"));
    assert.throws(() => freshDirectory(root), /must be new/);
    assert.throws(
      () => freshDirectory(join(repo, "nested", "proof")),
      /outside a Git/,
    );
    symlinkSync(repo, join(root, "alias"));
    assert.throws(
      () => freshDirectory(join(root, "alias", "proof")),
      /outside a Git/,
    );
    assert.equal(freshDirectory(join(root, "proof")), join(root, "proof"));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("live mode requires a successful rehearsal on the same source tree", () => {
  const source = { commit: "one", source_sha256: "tree" };
  const report = {
    mode: "offline",
    status: "passed",
    source,
    checks: { reopened_after_restart: true },
  };
  requireRehearsal(report, source);
  for (const change of [
    { mode: "live" },
    { status: "failed" },
    { source: { ...source, source_sha256: "changed" } },
    { checks: {} },
  ])
    assert.throws(() => requireRehearsal({ ...report, ...change }, source));
});

test("CLI rejects recording mistakes before creating output or starting the app", () => {
  const root = mkdtempSync(join(tmpdir(), "raga-record-cli-"));
  const recorder = fileURLToPath(new URL("./record.mjs", import.meta.url));
  try {
    for (const [args, expected] of [
      [["--budget", "4.860568"], /two decimal places/],
      [["--mode", "live"], /requires explicit approval/],
    ]) {
      const output = join(root, "proof");
      const result = spawnSync(
        process.execPath,
        [recorder, "--output", output, ...args],
        { encoding: "utf8" },
      );
      assert.equal(result.status, 1);
      assert.match(result.stderr, expected);
      assert.equal(existsSync(output), false);
    }
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
