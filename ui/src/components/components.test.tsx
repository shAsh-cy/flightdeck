import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { fixtures, isCommand } from "../test-utils";
import { LoadError } from "../lib/load";
import { Badge, toneIcon } from "./Badge";
import { BandChart, Legend, Marker, shapeOf, spreadLabels, type BandSeries } from "./BandChart";
import { CommandLine } from "./CommandLine";
import { DataNotice } from "./DataNotice";
import { DataTable } from "./DataTable";
import { binLabel, binOf, Heatmap, HeatLegend } from "./Heatmap";
import { Icon } from "./Icon";
import { ErrorPanel, LoadingPanel, StatePanel } from "./StatePanel";
import { EmptySlot, StepCard } from "./StepCard";
import { Tabs } from "./Tabs";
import { ThemeToggle } from "./ThemeToggle";

describe("Icon and Badge", () => {
  it("hides decorative icons and labels meaningful ones", () => {
    const { container } = render(<Icon name="check" />);
    expect(container.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    render(<Icon name="cross" label="Failed" />);
    expect(screen.getByRole("img", { name: "Failed" })).toBeDefined();
  });

  it("renders text with a tone", () => {
    render(<Badge tone="bad" icon={toneIcon("bad")}>Regression</Badge>);
    expect(screen.getByText("Regression").parentElement?.className).toContain("badge--bad");
    expect(toneIcon("good")).toBe("check");
  });
});

describe("Tabs", () => {
  it("marks the current item", () => {
    render(<Tabs label="Views" items={[{ id: "a", label: "A", href: "#/a" }, { id: "b", label: "B", href: "#/b" }]} current="b" />);
    expect(screen.getByRole("link", { name: "B" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("link", { name: "A" }).getAttribute("aria-current")).toBeNull();
  });
});

describe("CommandLine", () => {
  it("copies the command and says so", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    render(<CommandLine command="make report" />);
    fireEvent.click(screen.getByRole("button", { name: "Copy command: make report" }));
    expect(await screen.findByText("Copied")).toBeDefined();
    expect(writeText).toHaveBeenCalledWith("make report");
  });

  it("keeps every word of the command in one box and the text whole", () => {
    const { container } = render(<CommandLine command="flightdeck replay --corpus sim" />);
    const code = container.querySelector("code");
    expect(code?.textContent).toBe("flightdeck replay --corpus sim");
    expect([...(code?.children ?? [])].map((word) => word.textContent)).toEqual(["flightdeck", "replay", "--corpus", "sim"]);
  });

  it("explains when copying fails", async () => {
    vi.stubGlobal("navigator", { clipboard: { writeText: () => Promise.reject(new Error("denied")) } });
    render(<CommandLine command="make report" label="Run it" />);
    expect(screen.getByText("Run it")).toBeDefined();
    fireEvent.click(screen.getByRole("button"));
    expect(await screen.findByText(/Copy failed/)).toBeDefined();
  });
});

describe("StatePanel", () => {
  it("renders each kind with the right role", () => {
    render(<LoadingPanel what="things" />);
    expect(screen.getByRole("status").textContent).toContain("Loading things");
    render(<StatePanel kind="not-run" title="Not run" command="make x" />);
    expect(screen.getByText(isCommand("make x"))).toBeDefined();
  });

  it("draws a different instrument for each kind", () => {
    const drawings = (["loading", "empty", "error", "not-run", "notice"] as const).map((kind) => {
      const { container } = render(<StatePanel kind={kind} title={kind} />);
      return container.querySelector(".state__dial")?.innerHTML;
    });
    expect(new Set(drawings).size).toBe(5);
  });

  it("shows a fetch error and an invalid-data error with a retry", () => {
    const retry = vi.fn();
    const { unmount } = render(<ErrorPanel what="the gate results" error={new LoadError("fetch", "data/gate.json", "HTTP 500")} retry={retry} regenerate="make report" />);
    expect(screen.getByRole("alert").textContent).toContain("Could not load the gate results");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalled();
    unmount();
    render(<ErrorPanel what="the gate results" error={new LoadError("invalid", "data/gate.json", "gate.rows: expected a list")} retry={retry} regenerate="make report" />);
    expect(screen.getByRole("alert").textContent).toContain("The file behind the gate results is not valid");
    expect(screen.getByRole("button", { name: "Load again after regenerating" })).toBeDefined();
  });
});

describe("DataTable", () => {
  it("renders headers, cells and numeric columns", () => {
    render(<DataTable caption="Numbers" headers={["Name", "Count"]} numeric={[1]} rows={[["a", 1], ["b", 2]]} />);
    const table = screen.getByRole("table", { name: "Numbers" });
    expect(within(table).getAllByRole("row")).toHaveLength(3);
    expect(within(table).getByText("2").className).toBe("num");
  });
});

describe("StepCard", () => {
  const scenario = fixtures.scenario();
  const faulted = scenario.baseline.steps[3];
  if (faulted === undefined) throw new Error("fixture");

  it("shows the fault operator and the full text when expanded", () => {
    const onSelect = vi.fn();
    render(<StepCard number={1} step={faulted} lane="Baseline" expanded onSelect={onSelect} />);
    expect(screen.getAllByText("timeout_after_commit").length).toBeGreaterThan(0);
    expect(screen.getByText("Request key")).toBeDefined();
    fireEvent.click(screen.getByRole("button", { expanded: true }));
    expect(onSelect).toHaveBeenCalled();
  });

  it("shows a one-line summary when collapsed, and error badges", () => {
    render(<StepCard number={1} step={{ ...faulted, status: "error", faults: [] }} lane="Candidate" expanded={false} />);
    expect(screen.getByText("Error")).toBeDefined();
    expect(screen.queryByText("Request key")).toBeNull();
    render(<StepCard number={1} step={{ ...faulted, status: "fault", faults: [], kind: "notification" }} lane="Candidate" expanded={false} />);
    expect(screen.getByText("Fault")).toBeDefined();
    expect(screen.getByText("Notification")).toBeDefined();
  });

  it("renders recorded text as text, never as markup", () => {
    const { container } = render(<StepCard number={1} step={{ ...faulted, response_text: "<img src=x onerror=alert(1)>" }} lane="Baseline" expanded />);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeDefined();
  });

  it("marks an empty slot", () => {
    render(<EmptySlot lane="Candidate" />);
    expect(screen.getByText("No step in the candidate")).toBeDefined();
  });
});

describe("BandChart", () => {
  const series: BandSeries[] = [0, 1, 2].map((slot) => ({
    id: String(slot),
    label: `Series ${String(slot)}`,
    slot,
    points: [1, 2, 3].map((k) => ({ k, n_tasks: 24, interval: { estimate: 0.9 - slot * 0.2 - k * 0.05, lo: 0.5, hi: 0.95 }, excluded_tasks: k === 3 ? ["t1"] : [] })),
  }));

  it("draws a labelled chart with a band, line and marker per series", () => {
    const { container } = render(<BandChart title="Chart" description="Desc" series={series} />);
    expect(screen.getByRole("img", { name: /Chart/ })).toBeDefined();
    expect(container.querySelectorAll(".series__band")).toHaveLength(3);
    expect(container.querySelectorAll(".series__marker")).toHaveLength(9);
    expect(screen.getByText("pass^k (%)")).toBeDefined();
    expect(container.textContent).toContain("1 excluded with fewer than k trials");
  });

  it("draws no path for a series without points", () => {
    const empty: BandSeries = { id: "e", label: "Empty", slot: 3, points: [] };
    const { container } = render(<BandChart title="Chart" description="Desc" series={[...series, empty]} />);
    expect(container.querySelectorAll(".series__band")).toHaveLength(3);
    expect(container.querySelectorAll(".series--3 path")).toHaveLength(0);
    for (const path of container.querySelectorAll("path")) expect(path.getAttribute("d")).not.toBe("M");
  });

  it("draws every marker shape and a legend", () => {
    const { container } = render(
      <svg>
        <Marker shape="diamond" x={0} y={0} />
      </svg>,
    );
    expect(container.querySelector("path")).not.toBeNull();
    expect(shapeOf(5)).toBe("square");
    render(<Legend series={series} />);
    expect(screen.getByText("95% interval (task-level bootstrap)")).toBeDefined();
  });

  it("spreads end labels so they do not overlap", () => {
    expect(spreadLabels([100, 105, 50], 16)).toEqual([100, 116, 50]);
  });
});

describe("Heatmap", () => {
  it("bins values and labels the bins", () => {
    expect(binOf(0.3)).toBe(0);
    expect(binOf(0.95)).toBe(5);
    expect(binLabel(0)).toBe("below 50%");
    expect(binLabel(5)).toBe("90% to 100%");
  });

  it("prints value and n in every cell", () => {
    const cells = fixtures.reliability().heatmap;
    const { container } = render(<Heatmap cells={cells} title="Heat" />);
    expect(container.querySelectorAll(".heat")).toHaveLength(cells.length);
    expect(container.textContent).toContain("n=192");
    expect(container.textContent).toContain("simulated");
    render(<HeatLegend />);
    expect(screen.getByRole("list", { name: /Colour scale/ })).toBeDefined();
  });
});

describe("ThemeToggle", () => {
  it("is a switch, on for night, that changes the theme and remembers it", async () => {
    render(<ThemeToggle />);
    const toggle = screen.getByRole("switch", { name: "Night theme" });
    expect(toggle.getAttribute("aria-checked")).toBe("true");
    await userEvent.click(toggle);
    expect(toggle.getAttribute("aria-checked")).toBe("false");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.localStorage.getItem("flightdeck.theme")).toBe("light");
    await userEvent.click(toggle);
    expect(document.documentElement.dataset.theme).toBe("dark");
  });
});

describe("DataNotice", () => {
  const meta = { schema_version: 1, data_commit: "e85246f", command: "make report" };

  it("is silent for fresh data and without metadata", () => {
    const { container } = render(<DataNotice meta={meta} error={null} resultsCommit={null} />);
    expect(container.textContent).toBe("");
    render(<DataNotice meta={null} error={null} resultsCommit={null} />);
  });

  it("explains stale data with its commit", () => {
    const { container } = render(<DataNotice meta={{ ...meta, schema_version: 3 }} error={null} resultsCommit={null} />);
    expect(screen.getByText("Stale data")).toBeDefined();
    expect(screen.getByText("e85246f")).toBeDefined();
    expect(container.querySelector(".banner")?.textContent).toContain("schema version 3");
  });

  it("names a newer results commit", () => {
    const { container } = render(<DataNotice meta={meta} error={null} resultsCommit="abc1234" />);
    expect(container.querySelector(".banner")?.textContent).toContain("Results changed in commit abc1234");
  });

  it("reports missing metadata", () => {
    act(() => {
      render(<DataNotice meta={null} error={new LoadError("fetch", "data/meta.json", "HTTP 404")} resultsCommit={null} />);
    });
    expect(screen.getByRole("alert").textContent).toContain("Data provenance is unknown");
  });
});
