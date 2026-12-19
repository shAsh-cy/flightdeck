import { describe, expect, it } from "vitest";
import { arr, bool, int, InvalidDataError, nullable, num, obj, oneOf, optional, str } from "./validate";

describe("validate", () => {
  it("accepts values of the right type and returns them unchanged", () => {
    expect(str("a", "p")).toBe("a");
    expect(num(1.5, "p")).toBe(1.5);
    expect(int(3, "p")).toBe(3);
    expect(bool(false, "p")).toBe(false);
    expect(oneOf(["a", "b"] as const)("b", "p")).toBe("b");
    expect(nullable(str)(null, "p")).toBeNull();
    expect(optional(str)(undefined, "p")).toBeUndefined();
    expect(optional(str)("x", "p")).toBe("x");
    const list = [1, 2];
    expect(arr(int)(list, "p")).toBe(list);
  });

  it.each([
    [() => str(1, "a.b"), "a.b: expected a string"],
    [() => num("1", "n"), "n: expected a number"],
    [() => num(Number.NaN, "n"), "n: expected a number"],
    [() => int(1.5, "i"), "i: expected an integer"],
    [() => bool("true", "b"), "b: expected true or false"],
    [() => oneOf(["a", "b"] as const)("c", "e"), "e: expected one of a, b"],
    [() => arr(str)({}, "l"), "l: expected a list"],
    [() => arr(str)(["a", 2], "l"), "l[1]: expected a string"],
    [() => nullable(str)(3, "n"), "n: expected a string"],
  ])("rejects a wrong value with its path (%#)", (run, message) => {
    expect(run).toThrow(message);
  });

  it("checks declared keys of an object and names the path", () => {
    const check = obj<{ a: string; b?: number }>({ a: str, b: optional(num) });
    const value = { a: "x", extra: true };
    expect(check(value, "root")).toBe(value);
    expect(() => check({ a: 1 }, "root")).toThrow("root.a: expected a string");
    expect(() => check(null, "root")).toThrow("root: expected an object");
    expect(() => check([], "root")).toThrow("root: expected an object");
  });

  it("raises InvalidDataError with the path", () => {
    try {
      str(0, "x.y");
      expect.unreachable();
    } catch (error) {
      expect(error).toBeInstanceOf(InvalidDataError);
      expect((error as InvalidDataError).path).toBe("x.y");
    }
  });
});
