import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { GateReport, Scenario } from "../../generated/results";
import { LoadError } from "../../lib/load";
import type { Resource } from "../../lib/useResource";
import { fixtures } from "../../test-utils";
import { keyTick } from "./flight/Scrubber";
import { titleBeside } from "./HeroHead";
import { ScenarioDiff } from "./ScenarioDiff";
import { shortName } from "./ScenarioSwitcher";

const READY: Resource<GateReport> = { status: "ready", data: fixtures.gate() };

function show(scenario: Scenario = fixtures.scenario(), gate: Resource<GateReport> = READY) {
  return render(<ScenarioDiff scenario={scenario} curated notice="simulated model" gate={gate} />);
}

const slider = () => screen.getByRole("slider", { name: "Waypoint" });
const current = () => screen.getByRole("button", { current: "step" }).textContent;

/** The one selection as each part of the view shows it. */
function shown(container: HTMLElement) {
  return {
    slider: slider().getAttribute("aria-valuetext"),
    cards: container.querySelector(".hero-cards__state")?.textContent,
    tape: container.querySelector(".row--selected")?.getAttribute("data-rows"),
  };
}

describe("one selection", () => {
  it("opens on the first divergence everywhere", () => {
    const { container } = show();
    expect(shown(container)).toEqual({
      slider: "Waypoint 4 of 8: issue_refund, first divergence, injected fault: timeout after commit",
      cards: "Waypoint 4: the runs part here",
      tape: "3 4",
    });
    expect(current()).toContain("Step 3 is the first divergence");
  });

  it("follows the scrubber, in the walkthrough, the cards and the tape", () => {
    const { container } = show();
    fireEvent.change(slider(), { target: { value: "7" } });
    expect(shown(container)).toMatchObject({ cards: "Waypoint 8: the runs differ", tape: "10 11" });
    expect(current()).toContain("The candidate reports done");
    fireEvent.change(slider(), { target: { value: "1" } });
    expect(shown(container)).toMatchObject({ cards: "Waypoint 2: both runs match", tape: "1" });
    expect(current()).toContain("The first 3 steps are identical");
  });

  it("steps with the buttons and stops at both ends", async () => {
    const { container } = show();
    const [previous, next] = [screen.getByRole("button", { name: "Previous waypoint" }), screen.getByRole("button", { name: "Next waypoint" })];
    for (let i = 0; i < 3; i += 1) await userEvent.click(previous);
    expect(shown(container).slider).toContain("Waypoint 1 of 8");
    expect(previous).toHaveProperty("disabled", true);
    for (let i = 0; i < 7; i += 1) await userEvent.click(next);
    expect(shown(container).slider).toContain("Waypoint 8 of 8");
    expect(next).toHaveProperty("disabled", true);
  });

  it("follows a walkthrough line and a step opened on the tape", async () => {
    const { container } = show();
    await userEvent.click(screen.getByRole("button", { name: /Both agents retry/ }));
    expect(shown(container).cards).toBe("Waypoint 5: the runs differ");
    await userEvent.click(within(screen.getByRole("article", { name: "Candidate step 7, send_email" })).getByRole("button"));
    expect(shown(container).cards).toBe("Waypoint 7: both runs match");
  });

  it("follows a click on the map", () => {
    const { container } = show();
    fireEvent.click(screen.getByRole("img", { name: /^Flight map with 8 waypoints/ }));
    expect(shown(container).slider).toContain("Waypoint 1 of 8");
  });

  it("brings the current walkthrough line to the top of its panel", () => {
    const scrolled: string[] = [];
    Object.defineProperty(HTMLElement.prototype, "scrollBy", { value: function (this: HTMLElement) { scrolled.push(this.className); }, configurable: true });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      return new DOMRect(0, this.getAttribute("aria-current") === "step" ? 500 : 0, 10, 100);
    });
    show();
    expect(scrolled).toContain("narration__list");
    Reflect.deleteProperty(HTMLElement.prototype, "scrollBy");
  });

  it("replays from the divergence with a new map", async () => {
    const { container } = show();
    const map = container.querySelector(".map");
    fireEvent.change(slider(), { target: { value: "0" } });
    await userEvent.click(screen.getByRole("button", { name: "Replay the flight" }));
    expect(shown(container).cards).toBe("Waypoint 4: the runs part here");
    expect(container.querySelector(".map")).not.toBe(map);
  });
});

describe("the ending", () => {
  it("states the decision with the trials of each strategy", () => {
    show();
    const verdict = within(screen.getByRole("region", { name: "REGRESSION caught" }));
    expect(verdict.getAllByRole("listitem").map((row) => row.textContent)).toEqual([
      "Fixed-n384 caught",
      "Sequential40 caught",
      "Sequential with impact selection40 caught",
    ]);
  });

  it("links a miss to its recorded decision", () => {
    const gate = fixtures.gate();
    const rows = gate.rows.map((row) => ({ ...row, decision: "pass" as const }));
    show(fixtures.scenario(), { status: "ready", data: { ...gate, rows } });
    const verdict = within(screen.getByRole("region", { name: "MISSED by the gate" }));
    expect(verdict.getByRole("link", { name: /recorded decision/ }).getAttribute("href")).toBe("#/gate");
    expect(verdict.getByText("384")).toBeDefined();
  });

  it("compares model tokens for a replay without a change", () => {
    const same = fixtures.identical();
    show({ ...same, mutant: null, candidate: { ...same.candidate, tokens: 0 } });
    const verdict = within(screen.getByRole("region", { name: "CLEARED as unchanged" }));
    expect(verdict.getAllByRole("listitem").map((row) => row.textContent)).toEqual(["Recorded run2,410 tokens", "Replay0 tokens"]);
  });

  it("says so while the gate report loads and when it cannot be read", () => {
    const { unmount } = show(fixtures.scenario(), { status: "loading" });
    expect(screen.getByRole("heading", { name: "Loading the gate decision" })).toBeDefined();
    unmount();
    show(fixtures.scenario(), { status: "error", error: new LoadError("fetch", "data/gate.json", "HTTP 404") });
    expect(screen.getByRole("heading", { name: "Could not load the gate decision" })).toBeDefined();
    expect(screen.queryByText(/NO DECISION/)).toBeNull();
  });
});

describe("names and ticks", () => {
  it("does not repeat the change id beside its plate", () => {
    expect(titleBeside("M12", "M12: one tool is removed")).toBe("One tool is removed");
    expect(titleBeside("M12", "M12: get_refund_status removed")).toBe("get_refund_status removed");
    expect(titleBeside("M01", "A retry refunds twice")).toBe("A retry refunds twice");
    expect(titleBeside(null, "Nothing changed")).toBe("Nothing changed");
  });

  it("shortens scenario ids to words", () => {
    expect(shortName("pagination-stopped-early")).toBe("Pagination stopped early");
    expect(shortName("change-m02")).toBe("Change M02");
  });

  it("keeps the ends and every fifth number, away from the last", () => {
    const kept = (count: number) => Array.from({ length: count }, (_, i) => i).filter((i) => keyTick(i, count)).map((i) => i + 1);
    expect(kept(12)).toEqual([1, 5, 10, 12]);
    expect(kept(11)).toEqual([1, 5, 11]);
    expect(kept(1)).toEqual([1]);
  });

  it("says when a side has no step at a waypoint", () => {
    const base = fixtures.scenario();
    show({ ...base, alignment: base.alignment.map((row, i) => (i === 4 ? { op: "base_only" as const, base: 4, cand: null, differs: true } : row)) });
    fireEvent.change(slider(), { target: { value: "4" } });
    expect(screen.getAllByText(/has no step at this waypoint/).length).toBeGreaterThan(0);
  });
});
