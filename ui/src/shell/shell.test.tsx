import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Evidence } from "../generated/results";
import { SETTLED, type Draw } from "../design/useCanvas";
import evidence from "../test-fixtures/evidence.json";
import { bezelsFor } from "./drawBezels";
import { drawRadar } from "./drawRadar";
import { MagneticButton } from "./MagneticButton";
import { NotFound } from "./NotFound";
import { OgCard, splitReading } from "./OgCard";

/** jsdom has no PointerEvent fields on synthetic events, so the test builds its own. */
function pointer(type: string, init: { x: number; y: number; pointerType: string }): Event {
  const event = new MouseEvent(type, { bubbles: true, clientX: init.x, clientY: init.y });
  Object.defineProperty(event, "pointerType", { value: init.pointerType });
  return event;
}

function hover(element: HTMLElement, pointerType: string): void {
  vi.spyOn(element, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 100, 40));
  act(() => {
    element.dispatchEvent(pointer("pointerover", { x: 50, y: 20, pointerType }));
    element.dispatchEvent(pointer("pointermove", { x: 100, y: 40, pointerType }));
  });
}

describe("MagneticButton", () => {
  it("is a link with href and a button without", () => {
    const onClick = vi.fn();
    render(<><MagneticButton href="#/x">Go</MagneticButton><MagneticButton onClick={onClick}>Run</MagneticButton></>);
    expect(screen.getByRole("link", { name: "Go" }).getAttribute("href")).toBe("#/x");
    fireEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(onClick).toHaveBeenCalledOnce();
  });

  it("leans towards a mouse and springs back", () => {
    render(<MagneticButton>Run</MagneticButton>);
    const button = screen.getByRole("button");
    hover(button, "mouse");
    expect(button.style.transform).toBe("translate(11px, 4.4px)");
    act(() => { button.dispatchEvent(pointer("pointerout", { x: 200, y: 200, pointerType: "mouse" })); });
    expect(button.style.transform).toBe("translate(0px)");
  });

  it("stays still for touch and under reduced motion", () => {
    render(<MagneticButton>Run</MagneticButton>);
    const button = screen.getByRole("button");
    hover(button, "touch");
    expect(button.style.transform).toBe("");
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true })));
    hover(button, "mouse");
    expect(button.style.transform).toBe("");
  });
});

describe("NotFound", () => {
  it("names the address as text and leads home", () => {
    const { container } = render(<NotFound path="/flightdeck/<b>x</b>" home="/flightdeck/" />);
    expect(screen.getByRole("heading", { level: 1, name: "Off the flight plan" })).toBeDefined();
    expect(screen.getByText("/flightdeck/<b>x</b>")).toBeDefined();
    expect(container.querySelector("b")).toBeNull();
    expect(screen.getByRole("link", { name: "Return to base" }).getAttribute("href")).toBe("/flightdeck/");
  });
});

describe("OgCard", () => {
  const ready = { status: "ready", data: evidence as Evidence } as const;

  it("shows the first two evidence items and the simulated plate", () => {
    render(<OgCard evidence={ready} notice="simulated model, not a measurement of any LLM" />);
    expect(screen.getByText("744 of 744")).toBeDefined();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByText("Simulated")).toBeDefined();
    expect(screen.getByRole("main").dataset.ready).toBe("");
  });

  it("is not marked ready before the evidence is", () => {
    render(<OgCard evidence={{ status: "loading" }} notice="n" />);
    expect(screen.getByRole("main").dataset.ready).toBeUndefined();
  });

  it("splits a figure from its qualification", () => {
    expect(splitReading("10 of 15 (sequential), 0 of 5")).toEqual({ figure: "10 of 15", rest: "(sequential), 0 of 5" });
    expect(splitReading("18 ms")).toEqual({ figure: "18 ms", rest: "" });
  });
});

describe("canvas drawings", () => {
  let texts: string[];
  let arcs: number;
  let ctx: CanvasRenderingContext2D;

  beforeEach(() => {
    texts = [];
    arcs = 0;
    const gradient = { addColorStop: vi.fn() };
    const known: Record<string, unknown> = {
      canvas: document.createElement("canvas"),
      createConicGradient: () => gradient,
      fillText: (text: string) => { texts.push(text); },
      arc: () => { arcs += 1; },
    };
    ctx = new Proxy(known, { get: (target, key: string) => target[key] ?? vi.fn(), set: () => true }) as unknown as CanvasRenderingContext2D;
  });

  const at = (draw: Draw, time: number) => draw({ ctx, width: 400, height: 300, time });

  it("draw the bezels once and stop", () => {
    const draw = bezelsFor(() => ({ construction: "#111", bezel: "#222", sky: "#333", ink: "#444" }));
    expect(at(draw, 100)).toBe(true);
    expect(arcs).toBeGreaterThan(3);
    expect(at(draw, 5000)).toBe(false);
  });

  it("keep the radar turning, with its contact labelled in motion and at rest", () => {
    expect(at(drawRadar, 100)).toBe(true);
    at(drawRadar, SETTLED);
    expect(texts).toEqual(["NO REPLY", "NO REPLY"]);
  });
});
