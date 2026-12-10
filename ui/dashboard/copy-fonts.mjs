// Copies the bundled fonts (and their licence) next to the dashboard and app pages.
// Run after changing @fontsource versions: node copy-fonts.mjs
import { copyFileSync, readFileSync, writeFileSync } from "node:fs";

const fonts = {
  "inter.woff2": "node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2",
  "jetbrains-mono.woff2": "node_modules/@fontsource-variable/jetbrains-mono/files/jetbrains-mono-latin-wght-normal.woff2",
};
const licence = [
  "Inter (https://github.com/rsms/inter)",
  readFileSync("node_modules/@fontsource-variable/inter/LICENSE", "utf8"),
  "JetBrains Mono (https://github.com/JetBrains/JetBrainsMono)",
  readFileSync("node_modules/@fontsource-variable/jetbrains-mono/LICENSE", "utf8"),
].join("\n\n");
for (const dir of ["../../src/gitforge/dashboard/static", "../../src/gitforge/app/static"]) {
  for (const [name, source] of Object.entries(fonts)) copyFileSync(source, `${dir}/${name}`);
  writeFileSync(`${dir}/fonts-LICENSE.txt`, licence);
}
console.log("fonts copied");
