import { act, render } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cssColor, SETTLED, useCanvas, type Draw } from "./useCanvas";

let frames: Map<number, FrameRequestCallback>;
let intersect: (visible: boolean) => void;
let disconnected: number;

function Probe({ draw }: { draw: Draw }) {
  return <canvas ref={useCanvas(draw)} />;
}

/** Runs the frames requested so far, at the given time. */
function runFrame(now: number): void {
  const due = [...frames.values()];
  frames.clear();
  act(() => { due.forEach((callback) => { callback(now); }); });
}

function setHidden(hidden: boolean): void {
  vi.spyOn(document, "hidden", "get").mockReturnValue(hidden);
  document.dispatchEvent(new Event("visibilitychange"));
}

beforeEach(() => {
  frames = new Map();
  disconnected = 0;
  let next = 0;
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
    next += 1;
    frames.set(next, callback);
    return next;
  });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => { frames.delete(id); });
  vi.stubGlobal("IntersectionObserver", class {
    constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
      intersect = (visible) => { callback([{ isIntersecting: visible }]); };
    }
    observe = vi.fn();
    disconnect = () => { disconnected += 1; };
  });
  vi.stubGlobal("ResizeObserver", class {
    observe = vi.fn();
    disconnect = () => { disconnected += 1; };
  });
  vi.stubGlobal("devicePixelRatio", 3);
  const context = { setTransform: vi.fn(), clearRect: vi.fn() } as unknown as CanvasRenderingContext2D;
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(context);
  vi.spyOn(HTMLCanvasElement.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 100, 50));
});

describe("useCanvas", () => {
  it("draws only while on screen, counting visible time", () => {
    const times: number[] = [];
    render(<Probe draw={({ time }) => times.push(time) > 0} />);
    expect(frames.size).toBe(0);
    intersect(true);
    runFrame(1000);
    runFrame(1016);
    intersect(false);
    expect(frames.size).toBe(0);
    intersect(true);
    runFrame(9000);
    runFrame(9010);
    expect(times).toEqual([0, 16, 16, 26]);
  });

  it("stops in a hidden tab and resumes after it", () => {
    render(<Probe draw={() => true} />);
    intersect(true);
    setHidden(true);
    expect(frames.size).toBe(0);
    setHidden(false);
    expect(frames.size).toBe(1);
  });

  it("sizes the canvas for the pixel ratio, at most 2", () => {
    const { container } = render(<Probe draw={() => false} />);
    intersect(true);
    runFrame(0);
    const canvas = container.querySelector("canvas");
    expect([canvas?.width, canvas?.height]).toEqual([200, 100]);
  });

  it("rests when the drawing is done and wakes for a new one", () => {
    const { rerender } = render(<Probe draw={() => false} />);
    intersect(true);
    runFrame(0);
    expect(frames.size).toBe(0);
    rerender(<Probe draw={() => true} />);
    expect(frames.size).toBe(1);
  });

  it("draws one settled frame under reduced motion", () => {
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true })));
    const draw = vi.fn<Draw>(() => true);
    render(<Probe draw={draw} />);
    intersect(true);
    runFrame(0);
    expect(draw.mock.calls[0]?.[0].time).toBe(SETTLED);
    expect(frames.size).toBe(0);
  });

  it("lets go of everything when it unmounts", () => {
    const { unmount } = render(<Probe draw={() => true} />);
    intersect(true);
    unmount();
    expect(frames.size).toBe(0);
    expect(disconnected).toBe(2);
  });
});

describe("cssColor", () => {
  it("reads a token without its spaces", () => {
    document.documentElement.style.setProperty("--accent", " #5cd9ff ");
    expect(cssColor(document.documentElement, "--accent")).toBe("#5cd9ff");
    document.documentElement.style.removeProperty("--accent");
  });
});
