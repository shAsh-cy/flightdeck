import { describe, expect, it } from "vitest";
import { stubFetch } from "../test-utils";
import { asLoadError, fetchJson, LoadError } from "./load";
import { checkMeta } from "./schemas";

const signal = () => new AbortController().signal;

describe("fetchJson", () => {
  it("returns checked data", async () => {
    stubFetch();
    const meta = await fetchJson("data/meta.json", checkMeta, signal());
    expect(meta.data_commit).toBe("e85246f");
  });

  it.each([
    ["network", "fetch", "the request failed"],
    [{ status: 500 }, "fetch", "HTTP 500"],
    ["bad-json", "invalid", "the file is not valid JSON"],
    [{ json: { schema_version: "1" } }, "invalid", "meta.schema_version: expected an integer"],
  ] as const)("reports %j as a %s error", async (reply, kind, message) => {
    stubFetch({ "data/meta.json": reply });
    const error = await fetchJson("data/meta.json", checkMeta, signal()).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(LoadError);
    expect((error as LoadError).kind).toBe(kind);
    expect((error as LoadError).message).toBe(message);
    expect((error as LoadError).url).toBe("data/meta.json");
  });

  it("passes an abort through unchanged", async () => {
    stubFetch();
    const controller = new AbortController();
    controller.abort();
    const error = await fetchJson("data/meta.json", checkMeta, controller.signal).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(DOMException);
  });

  it("does not hide programming errors in a check", async () => {
    stubFetch();
    const broken = () => {
      throw new RangeError("bug");
    };
    await expect(fetchJson("data/meta.json", broken, signal())).rejects.toThrow("bug");
  });
});

describe("asLoadError", () => {
  it("keeps a LoadError and wraps anything else", () => {
    const original = new LoadError("fetch", "u", "m");
    expect(asLoadError("u", original)).toBe(original);
    expect(asLoadError("u", new Error("boom")).message).toBe("boom");
    expect(asLoadError("u", "text").message).toBe("text");
  });
});
