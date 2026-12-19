import { describe, expect, it, vi } from "vitest";
import { readItem, writeItem } from "./storage";

describe("storage", () => {
  it("reads and writes localStorage", () => {
    expect(writeItem("k", "v")).toBe(true);
    expect(readItem("k")).toEqual({ ok: true, value: "v" });
    expect(readItem("missing")).toEqual({ ok: true, value: null });
  });

  it("reports failure instead of throwing when storage throws", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("denied", "SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("full", "QuotaExceededError");
    });
    expect(readItem("k")).toEqual({ ok: false });
    expect(writeItem("k", "v")).toBe(false);
  });
});
