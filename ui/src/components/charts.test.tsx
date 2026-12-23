import { act, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { FaultCell } from "../lib/schemas";
import { BandChart, type BandSeries } from "./BandChart";
import { chartLayout, spreadLabels, textWidth } from "./bandLayout";
import { Heatmap, splitClass } from "./Heatmap";

const interval = { estimate: 0.75, lo: 0.6, hi: 0.9 };
const cell: FaultCell = { fault_class: "tool:stale_read", model: "sim", simulated: true, success: interval, retention: { ...interval, estimate: 1.0798 }, n_trials: 24 };

describe("band chart layout", () => {
  it("keeps the longest end label inside the chart at any width", () => {
    for (const width of [280, 340, 640, 900]) {
      const layout = chartLayout(width, 8, ["No faults", "30% faults"]);
      expect(layout.x(8) + 12 + textWidth("30% faults")).toBeLessThanOrEqual(width);
      expect(layout.x(1)).toBe(layout.left);
      expect(layout.x(8)).toBeGreaterThan(layout.left + 100);
    }
  });

  it("keeps spread labels inside their bounds, in order and apart", () => {
    expect(spreadLabels([5, 8], 30, { min: 14, max: 200 })).toEqual([14, 44]);
    expect(spreadLabels([190, 195, 20], 30, { min: 14, max: 200 })).toEqual([170, 200, 20]);
  });

  it("redraws at the measured width of its box", () => {
    let resize: (entries: { contentRect: { width: number } }[]) => void = () => undefined;
    vi.stubGlobal("ResizeObserver", class {
      constructor(callback: typeof resize) { resize = callback; }
      observe() { /* the test reports the size */ }
      disconnect() { /* nothing to release */ }
    });
    const series: BandSeries[] = [{ id: "a", label: "No faults", slot: 0, points: [1, 2].map((k) => ({ k, n_tasks: 3, interval })) }];
    render(<BandChart title="Chart" description="d" series={series} metric="pass@k" axis="k: trials" />);
    const chart = screen.getByRole("img", { name: /Chart/ });
    expect(chart.getAttribute("width")).toBe("640");
    act(() => { resize([{ contentRect: { width: 340.6 } }]); });
    expect(chart.getAttribute("width")).toBe("340");
    act(() => { resize([]); });
    expect(chart.getAttribute("width")).toBe("340");
    expect(within(chart).getByText("pass@k (%)")).toBeDefined();
  });
});

describe("fault matrix", () => {
  it("prints success, interval, retention and n, and groups cells by channel", () => {
    render(<Heatmap title="Matrix" cells={[cell, { ...cell, fault_class: "model:timeout", retention: null, fired_trials: 9 }]} />);
    expect(screen.getAllByRole("heading", { level: 4 }).map((h) => h.textContent)).toEqual(["Faults on the tool channel", "Faults on the model channel"]);
    const [first, second] = screen.getAllByRole("listitem");
    expect(first?.textContent).toContain("stale_read75%95% interval 60% to 90%retention 1.08n=24");
    expect(first?.textContent).not.toContain("fired");
    expect(second?.textContent).toContain("retention undefined");
    expect(second?.textContent).toContain("n=24, fault fired in 9");
  });

  it("says a fault that never fired was not exercised, and shows no rate for it", () => {
    render(<Heatmap title="Matrix" cells={[{ ...cell, fired_trials: 0 }]} />);
    const item = screen.getByRole("listitem");
    expect(item.textContent).toBe("stale_readnot exercisedThe fault fired in none of its trials, n=24");
    expect(item.className).toContain("heat--idle");
  });

  it("splits a fault class into channel and operator", () => {
    expect(splitClass("tool:latency")).toEqual({ channel: "tool", operator: "latency" });
    expect(splitClass("tool timeout_before_commit")).toEqual({ channel: "tool", operator: "timeout_before_commit" });
    expect(splitClass("latency")).toEqual({ channel: "other", operator: "latency" });
  });
});
