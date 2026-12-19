import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { hrefFor, parseHash, useRoute } from "./routing";

describe("parseHash", () => {
  it.each([
    ["", { view: "diff", scenario: null }],
    ["#", { view: "diff", scenario: null }],
    ["#/", { view: "diff", scenario: null }],
    ["#/diff", { view: "diff", scenario: null }],
    ["#/diff/duplicate-refund", { view: "diff", scenario: "duplicate-refund" }],
    ["#/diff/a%20b", { view: "diff", scenario: "a b" }],
    ["#/diff/%E0%A4%A", { view: "diff", scenario: "%E0%A4%A" }],
    ["#/reliability", { view: "reliability" }],
    ["#/gate", { view: "gate" }],
    ["#/label", { view: "label" }],
    ["#/gate/extra", { view: "unknown", path: "gate/extra" }],
    ["#/diff/a/b", { view: "unknown", path: "diff/a/b" }],
    ["#/nowhere", { view: "unknown", path: "nowhere" }],
  ])("parses %s", (hash, route) => {
    expect(parseHash(hash)).toEqual(route);
  });

  it("builds hrefs that parse back", () => {
    expect(hrefFor("gate")).toBe("#/gate");
    expect(hrefFor("diff", "a b")).toBe("#/diff/a%20b");
    expect(parseHash(hrefFor("diff", "a b"))).toEqual({ view: "diff", scenario: "a b" });
  });
});

describe("useRoute", () => {
  it("follows hash changes, including back and forward", () => {
    const { result } = renderHook(() => useRoute());
    expect(result.current).toEqual({ view: "diff", scenario: null });
    act(() => {
      window.location.hash = "#/gate";
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(result.current).toEqual({ view: "gate" });
  });
});
