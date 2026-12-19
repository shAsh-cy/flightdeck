// Fails if the initial JavaScript in dist/ exceeds 150 KB gzip.
import { readdir, readFile } from "node:fs/promises";
import { gzipSync } from "node:zlib";

const LIMIT = 150 * 1024;
const dir = new URL("../dist/assets/", import.meta.url);
const files = (await readdir(dir)).filter((f) => f.endsWith(".js"));
let total = 0;
for (const f of files) {
  total += gzipSync(await readFile(new URL(f, dir))).length;
}
const kb = (total / 1024).toFixed(1);
console.log(`initial JavaScript: ${kb} KB gzip (limit 150 KB)`);
process.exit(total > LIMIT ? 1 : 0);
