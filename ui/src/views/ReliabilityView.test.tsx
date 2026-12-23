import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { FIXTURES, fixtures, stubFetch } from "../test-utils";
import { bandSeries, defaultModel, modelOptions, optionText, sampleText } from "./reliability/model";
import { ReliabilityView } from "./ReliabilityView";
import { sentence } from "./reliability/SeriesStatus";

const NOTICE = "simulated model, not a measurement of any LLM";

function renderView() {
  return render(<ReliabilityView notice={NOTICE} regenerate="flightdeck report" />);
}

describe("ReliabilityView", () => {
  it("shows the band chart, heatmap and safety table for the measured simulated model", async () => {
    stubFetch();
    const { container } = renderView();
    expect(screen.getByRole("status").textContent).toContain("Loading reliability results");
    expect(await screen.findByRole("img", { name: /pass\^k for k = 1 to 8, simulated-c0.9/ })).toBeDefined();
    expect(screen.getAllByText(NOTICE).length).toBeGreaterThan(0);
    expect(screen.getByRole("img", { name: /pass@k for k = 1 to 8, simulated-c0.9/ })).toBeDefined();
    expect([...container.querySelectorAll(".band-chart")].map((c) => c.querySelectorAll(".series").length)).toEqual([3, 3]);
    expect(screen.getByText("simulated-c0.9: 24 tasks, 8 trials per task at each fault rate, n = 576 trials.")).toBeDefined();
    expect(container.textContent).not.toMatch(/simulated[^.]*, measured/);
    expect(screen.getByRole("list", { name: "Legend" }).textContent).toContain("30% faults");
    const matrix = screen.getByRole("group", { name: /Success rate by fault class/ });
    expect(within(matrix).getAllByRole("listitem")).toHaveLength(fixtures.reliability().heatmap.length);
    expect(within(matrix).getAllByText(/^retention \d\.\d\d$/).length).toBeGreaterThan(0);
    expect(screen.getByRole("table", { name: "Counts of trials with each safety outcome" })).toBeDefined();
    expect(screen.getByText("calendar-07")).toBeDefined();
    expect(screen.getByText("E4a: not run")).toBeDefined();
  });

  it("writes a not-run reason as a sentence", () => {
    expect(sentence("no trials are in the run store")).toBe("No trials are in the run store.");
    expect(sentence("Owner-run on a local model.")).toBe("Owner-run on a local model.");
    expect(sentence("  ")).toBe("");
  });

  it("shows the exact command for a model that was not run", async () => {
    stubFetch();
    renderView();
    const select = await screen.findByRole("combobox", { name: "Model" });
    await userEvent.selectOptions(select, "qwen3.5-4b-q4_k_m");
    expect(screen.queryByRole("img", { name: /pass\^k for k/ })).toBeNull();
    const panel = screen.getByText("Experiment not run for qwen3.5-4b-q4_k_m").closest(".state");
    expect(panel?.textContent).toContain("make exp-local");
    expect(panel?.textContent).toContain("no faults, 10% faults, 30% faults");
  });

  it("labels a smoke run as a pipeline check, not a result", async () => {
    stubFetch();
    renderView();
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Model" }), "llama-3.1-8b-instant");
    expect(screen.getByText("Smoke run on llama-3.1-8b-instant: a pipeline check, not a result")).toBeDefined();
    expect(screen.queryByRole("img", { name: /pass\^k for k/ })).toBeNull();
  });

  it("has error, invalid and empty states", async () => {
    stubFetch({ "data/reliability.json": { status: 404 } });
    const first = renderView();
    expect((await screen.findByRole("alert")).textContent).toContain("Could not load the reliability results");
    first.unmount();

    stubFetch({ "data/reliability.json": { json: { ...(FIXTURES["data/reliability.json"] as object), series: "none" } } });
    const second = renderView();
    expect((await screen.findByRole("alert")).textContent).toContain("reliability.series: expected a list");
    second.unmount();

    stubFetch({ "data/reliability.json": { json: { series: [], heatmap: [], safety: [], not_run: [] } } });
    renderView();
    expect(await screen.findByText("No reliability results yet")).toBeDefined();
  });

  it("omits the heatmap and safety table when there are none", async () => {
    stubFetch({ "data/reliability.json": { json: { ...fixtures.reliability(), heatmap: [], safety: [], not_run: [] } } });
    renderView();
    await screen.findByRole("img", { name: /pass\^k for k/ });
    expect(screen.queryByRole("group", { name: /Success rate/ })).toBeNull();
    expect(screen.queryByText("Experiments not run")).toBeNull();
  });
});

describe("reliability model", () => {
  it("lists models with their best status and keeps colours per fault rate", () => {
    const report = fixtures.reliability();
    const options = modelOptions(report);
    expect(options.map(optionText)).toEqual([
      "simulated-c0.9 (simulated)",
      "simulated-c0.7 (simulated)",
      "qwen3.5-4b-q4_k_m (not run)",
      "llama-3.1-8b-instant (pipeline check)",
    ]);
    expect(defaultModel(options)).toBe("simulated-c0.9");
    expect(defaultModel([])).toBeNull();
    expect(defaultModel(options.slice(2))).toBe("qwen3.5-4b-q4_k_m");
    expect(optionText({ model: "m", status: "smoke", simulated: true })).toBe("m (simulated, pipeline check)");
    expect(optionText({ model: "m", status: "measured", simulated: false })).toBe("m (measured)");
    expect(sampleText(report, "qwen3.5-4b-q4_k_m")).toBe("");
    expect(bandSeries(report, "simulated-c0.7", "pass_hat_k").map((s) => s.slot)).toEqual([0, 1, 2]);
    expect(bandSeries(report, "simulated-c0.7", "pass_at_k")[0]?.points).toHaveLength(8);
    const smokeFirst = { ...report, series: [...report.series].reverse() };
    expect(modelOptions(smokeFirst).find((o) => o.model === "simulated-c0.9")?.status).toBe("measured");
  });

  it("shows the excluded tasks in the data table", async () => {
    stubFetch();
    renderView();
    const table = await screen.findByRole("table", { name: /pass\^k values/ });
    expect(within(table).getAllByRole("row").length).toBe(25);
  });
});
