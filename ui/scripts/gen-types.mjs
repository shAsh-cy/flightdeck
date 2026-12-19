// Generates src/generated/results.ts from ../schemas/results.schema.json.
// With --check, exits 1 if the committed file is stale.
import { readFile, writeFile } from "node:fs/promises";
import { compile } from "json-schema-to-typescript";

const schemaUrl = new URL("../../schemas/results.schema.json", import.meta.url);
const outUrl = new URL("../src/generated/results.ts", import.meta.url);
const schema = JSON.parse(await readFile(schemaUrl, "utf8"));
const banner = "// Generated from schemas/results.schema.json by scripts/gen-types.mjs. Do not edit.";
const ts = await compile(schema, "SiteData", {
  bannerComment: banner,
  additionalProperties: false,
  unreachableDefinitions: true,
  style: { singleQuote: false },
});
if (process.argv.includes("--check")) {
  const current = await readFile(outUrl, "utf8").catch(() => "");
  if (current !== ts) {
    console.error("src/generated/results.ts is stale: run make schemas");
    process.exit(1);
  }
} else {
  await writeFile(outUrl, ts);
}
