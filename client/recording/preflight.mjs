import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { existsSync, lstatSync, readFileSync, realpathSync } from "node:fs";
import { dirname, join, resolve } from "node:path";

export function budgetAmount(value) {
  if (!/^(0|[1-9]\d*)(\.\d{1,2})?$/.test(value))
    throw new Error(
      "Budget must be a positive dollar amount with at most two decimal places",
    );
  const amount = Number(value);
  if (amount <= 0 || !Number.isSafeInteger(Math.round(amount * 100)))
    throw new Error("Budget is outside the supported cent range");
  return amount.toFixed(2);
}

export function freshDirectory(value) {
  const directory = resolve(value);
  if (existsSync(directory))
    throw new Error(
      "Output directory must be new; previous proof is never overwritten",
    );
  let parent = dirname(directory);
  while (!existsSync(parent)) parent = dirname(parent);
  for (let current = realpathSync(parent); ; current = dirname(current)) {
    if (existsSync(join(current, ".git")))
      throw new Error("Recording output must be outside a Git checkout");
    if (current === dirname(current)) break;
  }
  return directory;
}

export function regularFile(value, limit) {
  const path = resolve(value);
  const info = lstatSync(path);
  if (
    !info.isFile() ||
    info.isSymbolicLink() ||
    info.size <= 0 ||
    info.size > limit
  )
    throw new Error("Input must be a bounded nonempty regular file");
  return path;
}

export function sourceIdentity(root) {
  const git = (args) =>
    execFileSync("git", args, { cwd: root, encoding: "utf8" });
  const paths = [
    ...new Set(
      git(["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
        .split("\0")
        .filter(Boolean),
    ),
  ].sort();
  const hash = createHash("sha256");
  for (const path of paths)
    hash
      .update(path + "\0")
      .update(readFileSync(join(root, path)))
      .update("\0");
  return {
    commit: git(["rev-parse", "HEAD"]).trim(),
    source_sha256: hash.digest("hex"),
    dirty: Boolean(git(["status", "--porcelain"]).trim()),
  };
}

export function requireRehearsal(report, identity) {
  if (
    report.mode !== "offline" ||
    report.status !== "passed" ||
    report.source?.source_sha256 !== identity.source_sha256 ||
    report.source?.commit !== identity.commit ||
    !report.checks?.reopened_after_restart
  )
    throw new Error(
      "Live recording requires a passing offline rehearsal for this exact commit and source tree",
    );
}

export function syntheticWav(duration = 32) {
  const rate = 22050,
    frames = duration * rate;
  const data = Buffer.alloc(44 + frames * 2);
  data.write("RIFF");
  data.writeUInt32LE(data.length - 8, 4);
  data.write("WAVEfmt ", 8);
  data.writeUInt32LE(16, 16);
  data.writeUInt16LE(1, 20);
  data.writeUInt16LE(1, 22);
  data.writeUInt32LE(rate, 24);
  data.writeUInt32LE(rate * 2, 28);
  data.writeUInt16LE(2, 32);
  data.writeUInt16LE(16, 34);
  data.write("data", 36);
  data.writeUInt32LE(frames * 2, 40);
  const notes = [0, 3, 7, 10, 12, 7, 5, 3];
  for (let i = 0; i < frames; i++) {
    const t = i / rate,
      f = 220 * 2 ** (notes[Math.floor(t * 2) % notes.length] / 12);
    const sample =
      5000 *
      Math.sin(2 * Math.PI * f * (t % 0.5)) *
      Math.sin(Math.PI * (t % 0.5) * 2) ** 2;
    data.writeInt16LE(Math.round(sample), 44 + i * 2);
  }
  return data;
}
