import { describe, expect, it } from "vitest";
import { staleness } from "./stale";

const meta = { schema_version: 1, data_commit: "e85246f", command: "make report" };

describe("staleness", () => {
  it("is fresh when the schema matches and no newer results commit is known", () => {
    expect(staleness(meta, null)).toEqual({ stale: false });
    expect(staleness(meta, "")).toEqual({ stale: false });
    expect(staleness(meta, "e85246f")).toEqual({ stale: false });
    expect(staleness({ ...meta, data_commit: "e85246f1a2b3" }, "e85246f")).toEqual({ stale: false });
  });

  it("is stale for another schema version", () => {
    expect(staleness({ ...meta, schema_version: 2 }, null)).toEqual({ stale: true, reason: "schema", found: 2 });
  });

  it("is stale when results changed in a later commit", () => {
    expect(staleness(meta, "1234567")).toEqual({ stale: true, reason: "commit", latest: "1234567" });
    expect(staleness({ ...meta, data_commit: "e85" }, "e85246f")).toEqual({ stale: true, reason: "commit", latest: "e85246f" });
  });
});
