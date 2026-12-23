// Fails if the JavaScript that index.html loads up front exceeds 150 KB gzip.
// Fonts and the preview image are outside that budget; each is listed with its size.
import { readdir, readFile, stat } from "node:fs/promises";
import { gzipSync } from "node:zlib";

const LIMIT = 150 * 1024;
const dist = new URL("../dist/", import.meta.url);
const kb = (bytes) => `${(bytes / 1024).toFixed(1)} KB`;

const html = await readFile(new URL("index.html", dist), "utf8");
const initial = [...html.matchAll(/(?:src|href)="[^"]*?(assets\/[^"]+\.js)"/g)].map((m) => m[1]);
if (initial.length === 0) throw new Error("dist/index.html loads no JavaScript: was the site built?");

let total = 0;
for (const file of initial) {
  const size = gzipSync(await readFile(new URL(file, dist))).length;
  total += size;
  console.log(`  ${file}: ${kb(size)} gzip`);
}
console.log(`initial JavaScript: ${kb(total)} gzip (limit 150 KB)`);

console.log("outside the budget:");
const fonts = (await readdir(new URL("fonts/", dist))).filter((f) => f.endsWith(".woff2")).sort();
for (const file of [...fonts.map((f) => `fonts/${f}`), "og.png"]) {
  console.log(`  ${file}: ${kb((await stat(new URL(file, dist))).size)}`);
}
process.exit(total > LIMIT ? 1 : 0);
