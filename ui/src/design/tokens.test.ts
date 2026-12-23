import { describe, expect, it } from "vitest";
import { clamp01, DURATION, easeInOut, easeOut, STAGGER } from "./motion";
import css from "./tokens.css?raw";

function milliseconds(token: string): number {
  const match = new RegExp(`--${token}:\\s*(\\d+)ms;`).exec(css);
  if (match?.[1] === undefined) throw new Error(`no --${token} in tokens.css`);
  return Number(match[1]);
}

function tokensOf(theme: string): string[] {
  const block = css.slice(css.indexOf(`:root[data-theme="${theme}"] {`));
  return [...block.slice(0, block.indexOf("\n}")).matchAll(/^\s*(--[\w-]+):/gm)].map((m) => m[1] ?? "");
}

describe("motion tokens", () => {
  it("are the same in tokens.css and motion.ts", () => {
    for (const [name, value] of Object.entries(DURATION)) expect(milliseconds(`dur-${name}`)).toBe(value);
    expect([...css.matchAll(/--dur-([\w-]+):/g)].map((m) => m[1])).toEqual(Object.keys(DURATION));
    expect(milliseconds("stagger")).toBe(STAGGER);
  });

  it("ease from 0 to 1 and hold outside that range", () => {
    for (const ease of [easeOut, easeInOut, clamp01]) {
      expect([ease(-1), ease(0), ease(1), ease(2)]).toEqual([0, 0, 1, 1]);
      expect(ease(0.3)).toBeLessThan(ease(0.6));
    }
    expect(easeOut(0.5)).toBeGreaterThan(0.5);
    expect(easeInOut(0.5)).toBe(0.5);
  });
});

describe("themes", () => {
  it("define the same tokens", () => {
    expect(tokensOf("light").length).toBeGreaterThan(40);
    expect(tokensOf("light")).toEqual(tokensOf("dark"));
  });
});
