import { describe, expect, it, vi } from "vitest";
import { scrollDelta, scrollToTop, scrollWithin } from "./scroll";

const BOX = { top: 100, bottom: 300 };

describe("scrolling", () => {
  it.each([
    ["is visible", { top: 150, bottom: 200 }, 0, 0],
    ["is above", { top: 40, bottom: 80 }, 0, -60],
    ["is below", { top: 320, bottom: 360 }, 0, 76],
    ["is under the sticky head", { top: 110, bottom: 160 }, 50, -40],
    ["is taller than the box", { top: 200, bottom: 600 }, 0, 100],
  ])("moves by the least that shows a target that %s", (_, target, headroom, expected) => {
    expect(scrollDelta(BOX, target, headroom)).toBe(expected);
  });

  it("brings a target to the top wherever it is", () => {
    expect(scrollToTop(BOX, { top: 180, bottom: 200 })).toBe(80);
  });

  it("scrolls the container, and does nothing without a container or a target", () => {
    const container = document.createElement("div");
    const scrollBy = vi.fn();
    Object.defineProperty(container, "scrollBy", { value: scrollBy });
    container.innerHTML = "<p></p>";
    scrollWithin(container, "p", () => 12);
    expect(scrollBy).toHaveBeenCalledWith({ top: 12, behavior: "smooth" });
    scrollWithin(container, "p", () => 0);
    scrollWithin(container, "em", () => 12);
    scrollWithin(null, "p", () => 12);
    expect(scrollBy).toHaveBeenCalledTimes(1);
  });
});
