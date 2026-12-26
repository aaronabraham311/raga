import { copyFileSync, mkdirSync, readdirSync, rmSync } from "node:fs";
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

rmSync(new URL("./public/licenses", import.meta.url), {
  recursive: true,
  force: true,
});
mkdirSync("public/licenses", { recursive: true });
copyFileSync("../LICENSE", "public/licenses/Raga-MIT.txt");
copyFileSync(
  "../THIRD_PARTY_NOTICES.md",
  "public/licenses/THIRD_PARTY_NOTICES.txt",
);
for (const [source, destination] of [
  ["@fontsource-variable/dm-sans/LICENSE", "DM-Sans-OFL.txt"],
  ["@fontsource-variable/manrope/LICENSE", "Manrope-OFL.txt"],
  ["lucide-react/LICENSE", "Lucide-LICENSE.txt"],
  ["next/license.md", "Next-MIT.txt"],
  ["react/LICENSE", "React-MIT.txt"],
  ["react-dom/LICENSE", "React-DOM-MIT.txt"],
  ["scheduler/LICENSE", "Scheduler-MIT.txt"],
  ["styled-jsx/license.md", "Styled-JSX-MIT.txt"],
  ["tailwindcss/LICENSE", "Tailwind-CSS-MIT.txt"],
  ["@swc/helpers/LICENSE", "SWC-Helpers-Apache-2.0.txt"],
]) {
  copyFileSync(
    resolve("node_modules", source),
    resolve("public/licenses", destination),
  );
}

const compiled = "node_modules/next/dist/compiled";
for (const name of readdirSync(compiled, { recursive: true }).sort()) {
  if (!/^(license|notice)(\.(txt|md))?$/i.test(basename(name))) continue;
  const destination = resolve("public/licenses/next-compiled", name);
  mkdirSync(dirname(destination), { recursive: true });
  copyFileSync(resolve(compiled, name), destination);
}
