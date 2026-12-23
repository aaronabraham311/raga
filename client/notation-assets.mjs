import { copyFileSync, mkdirSync } from "node:fs";
import { dirname, resolve, basename } from "node:path";
import { createRequire } from "node:module";

const dist = dirname(
  createRequire(import.meta.url).resolve("@coderline/alphatab"),
);
mkdirSync("public/notation", { recursive: true });
for (const name of [
  "alphaTab.min.js",
  "font/Bravura.woff2",
  "font/Bravura-OFL.txt",
  "../LICENSE",
]) {
  copyFileSync(resolve(dist, name), "public/notation/" + basename(name));
}
