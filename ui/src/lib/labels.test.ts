import { describe, expect, it } from "vitest";
import { mergeEntries, parseEntries, parseStored, serialise, toEntries } from "./labels";

const VALUES = ["correct", "incorrect"];

describe("labels", () => {
  it("parses an exported list", () => {
    const text = JSON.stringify([{ trajectory_id: "a", label: "correct", note: "fine" }]);
    expect(parseEntries(text, VALUES)).toEqual([{ trajectory_id: "a", label: "correct", note: "fine" }]);
  });

  it("rejects unknown labels, wrong shapes and invalid JSON", () => {
    expect(() => parseEntries(JSON.stringify([{ trajectory_id: "a", label: "maybe", note: "" }]), VALUES)).toThrow(
      "labels[0].label: expected one of correct, incorrect",
    );
    expect(() => parseEntries(JSON.stringify({ trajectory_id: "a" }), VALUES)).toThrow("labels: expected a list");
    expect(() => parseEntries("{", VALUES)).toThrow(SyntaxError);
  });

  it("merges entries, later ones winning", () => {
    const map = mergeEntries({ a: { label: "correct", note: "" } }, [{ trajectory_id: "a", label: "incorrect", note: "x" }]);
    expect(map).toEqual({ a: { label: "incorrect", note: "x" } });
  });

  it("ignores unreadable stored labels", () => {
    expect(parseStored(null, VALUES)).toEqual({});
    expect(parseStored("not json", VALUES)).toEqual({});
    expect(parseStored(JSON.stringify([{ trajectory_id: "a", label: "correct", note: "" }]), VALUES)).toEqual({ a: { label: "correct", note: "" } });
  });

  it("exports labelled entries only, sorted by id", () => {
    const map = { b: { label: "correct", note: "n" }, a: { label: "incorrect", note: "" }, c: { label: "", note: "draft" } };
    expect(toEntries(map).map((e) => e.trajectory_id)).toEqual(["a", "b"]);
    expect(JSON.parse(serialise(map))).toEqual([
      { trajectory_id: "a", label: "incorrect", note: "" },
      { trajectory_id: "b", label: "correct", note: "n" },
    ]);
  });
});
