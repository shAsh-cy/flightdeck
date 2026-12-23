import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SETTLED, type Frame } from "../../design/useCanvas";
import { drawParticles, ParticleNumber } from "./ParticleNumber";
import { FORMED, formation, parseCount, particleAt, scatter } from "./particles";

const BAR = { width: 240, height: 84, inked: (x: number, y: number) => x > 40 && x < 200 && y > 20 && y < 60 };

describe("particles", () => {
  it("reads the count from the evidence value only", () => {
    expect(parseCount("744 of 744")).toEqual({ done: 744, total: 744 });
    expect(parseCount("1,200 of 1,488")).toEqual({ done: 1200, total: 1488 });
    expect(parseCount("10 of 15 (sequential-impact)")).toBeNull();
    expect(parseCount("not run")).toBeNull();
  });

  it.each([1, 100, 744, 2000])("finds exactly %i places inside the shape", (count) => {
    const places = formation(BAR, count);
    expect(places).toHaveLength(count);
    expect(places.every(({ x, y }) => BAR.inked(Math.floor(x), Math.floor(y)))).toBe(true);
    expect(new Set(places.map(({ x, y }) => `${String(x)},${String(y)}`)).size).toBe(count);
  });

  it("returns fewer places only when the shape is too small", () => {
    expect(formation({ ...BAR, inked: () => false }, 10)).toEqual([]);
  });

  it("starts scattered in the box and ends in place", () => {
    const target = { x: 100, y: 40 };
    const start = particleAt(5, target, BAR, 0);
    expect(start).toEqual({ x: scatter(5, 1) * 240, y: scatter(5, 2) * 84 });
    expect(start).not.toEqual(target);
    expect(particleAt(5, target, BAR, FORMED)).toEqual(target);
  });

  it("draws one square per place and stops when settled", () => {
    const rect = vi.fn();
    const ctx = { fillStyle: "", beginPath: vi.fn(), rect, fill: vi.fn() } as unknown as CanvasRenderingContext2D;
    const frame = (time: number): Frame => ({ ctx, width: 240, height: 84, time });
    const places = formation(BAR, 744);
    expect(drawParticles(frame(0), places, "green")).toBe(true);
    expect(rect).toHaveBeenCalledTimes(744);
    expect(drawParticles(frame(SETTLED), places, "green")).toBe(false);
  });

  it("is hidden from readers, who get the value as text", () => {
    const { container } = render(<ParticleNumber count={744} />);
    const canvas = container.querySelector("canvas");
    expect(canvas?.getAttribute("aria-hidden")).toBe("true");
    expect(canvas?.dataset.fps).toBe("particles");
    expect(canvas?.dataset.particles).toBe("744");
  });
});
