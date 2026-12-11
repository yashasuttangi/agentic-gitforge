// Copies the bundled fonts (and their licence) next to the dashboard and app pages.
// Run after changing @fontsource versions: node copy-fonts.mjs
import { copyFileSync, readFileSync, writeFileSync } from "node:fs";

const mono = "node_modules/@fontsource/ibm-plex-mono/files/ibm-plex-mono-latin";
const fonts = {
  "ibm-plex-sans.woff2": "node_modules/@fontsource-variable/ibm-plex-sans/files/ibm-plex-sans-latin-wght-normal.woff2",
  "ibm-plex-mono-400.woff2": `${mono}-400-normal.woff2`,
  "ibm-plex-mono-500.woff2": `${mono}-500-normal.woff2`,
  "ibm-plex-mono-600.woff2": `${mono}-600-normal.woff2`,
};
const licence = [
  "IBM Plex Sans (https://github.com/IBM/plex)",
  readFileSync("node_modules/@fontsource-variable/ibm-plex-sans/LICENSE", "utf8"),
  "IBM Plex Mono (https://github.com/IBM/plex)",
  readFileSync("node_modules/@fontsource/ibm-plex-mono/LICENSE", "utf8"),
].join("\n\n");
for (const dir of ["../../src/gitforge/dashboard/static", "../../src/gitforge/app/static"]) {
  for (const [name, source] of Object.entries(fonts)) copyFileSync(source, `${dir}/${name}`);
  writeFileSync(`${dir}/fonts-LICENSE.txt`, licence);
}
console.log("fonts copied");
