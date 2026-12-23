import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { stubFetch } from "./test-utils";

function go(hash: string) {
  act(() => {
    window.location.hash = hash;
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
}

beforeEach(() => {
  window.sessionStorage.setItem("flightdeck.power-on", "seen");
});

describe("App", () => {
  it("lands on the diff view with the evidence strip and data provenance", async () => {
    stubFetch();
    render(<App />);
    expect(screen.getByRole("link", { name: /Flightdeck/ })).toBeDefined();
    expect(await screen.findByText("2 refunds for 1 order")).toBeDefined();
    expect(await screen.findByText("744 of 744")).toBeDefined();
    expect(screen.getByRole("navigation", { name: "Views" })).toBeDefined();
    expect(screen.getByRole("link", { name: "Diff" }).getAttribute("aria-current")).toBe("page");
    expect(await screen.findByText(/Data generated from commit/)).toBeDefined();
    expect(await screen.findByRole("heading", { level: 2, name: /of \d+ experiments complete/ })).toBeDefined();
  });

  it("routes between views by hash and moves focus to the main region", async () => {
    stubFetch();
    render(<App />);
    await screen.findByText("2 refunds for 1 order");
    go("#/gate");
    expect(await screen.findByRole("heading", { level: 1, name: /Does the gate catch/ })).toBeDefined();
    expect(document.activeElement?.id).toBe("main");
    go("#/reliability");
    expect(await screen.findByRole("heading", { level: 1, name: /succeed every time/ })).toBeDefined();
    go("#/label");
    expect(await screen.findByRole("heading", { level: 1, name: "Label trajectories" })).toBeDefined();
    go("#/diff/clean-replay");
    expect(await screen.findByText(/Identical: 7 of 7/)).toBeDefined();
    go("#/somewhere");
    expect(screen.getByRole("heading", { level: 1, name: "Off the flight plan" })).toBeDefined();
    expect(screen.getByText("#/somewhere")).toBeDefined();
  });

  it("shows stale data and a missing-metadata notice", async () => {
    stubFetch({ "data/meta.json": { json: { schema_version: 9, data_commit: "0123abc", command: "make report" } } });
    const { unmount } = render(<App />);
    expect(await screen.findByText("Stale data")).toBeDefined();
    unmount();
    stubFetch({ "data/meta.json": { status: 404 } });
    render(<App resultsCommit="abc" />);
    expect(await screen.findByText(/Data provenance is unknown/)).toBeDefined();
    expect(screen.getByText(/Data provenance unknown\./)).toBeDefined();
  });

  it("moves focus to the main region from the skip link", async () => {
    stubFetch();
    render(<App />);
    await userEvent.click(screen.getByRole("button", { name: "Skip to content" }));
    await waitFor(() => {
      expect(document.activeElement?.id).toBe("main");
    });
  });
});

describe("App on the first visit of a session", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  it("runs the checks on real data, then opens the view and remembers it", async () => {
    stubFetch();
    render(<App />);
    expect(screen.getByRole("progressbar", { name: "Checks" }).getAttribute("aria-valuenow")).toBe("0");
    expect(screen.queryByRole("main")).toBeNull();
    expect(await screen.findByText("Replay fidelity 744 of 744")).toBeDefined();
    expect(await screen.findByText("2 scenarios")).toBeDefined();
    expect(await screen.findByText("2 refunds for 1 order")).toBeDefined();
    await waitFor(() => {
      expect(screen.queryByRole("progressbar", { name: "Checks" })).toBeNull();
    });
    expect(window.sessionStorage.getItem("flightdeck.power-on")).toBe("seen");
  });

  it("opens on time with slow data and lets the view show its own state", async () => {
    stubFetch({ "data/scenarios/index.json": "pending" });
    render(<App />);
    expect(await screen.findByText("Loading scenarios")).toBeDefined();
  });

  it("shows a failed check and then the error in the view", async () => {
    stubFetch({ "data/evidence.json": { status: 500 } });
    render(<App />);
    expect(await screen.findByText("HTTP 500")).toBeDefined();
    expect(await screen.findByText("1 of 3 checks failed")).toBeDefined();
    expect((await screen.findByRole("alert")).textContent).toContain("Could not load evidence");
  });

  it("is skipped under reduced motion", () => {
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true })));
    stubFetch();
    render(<App />);
    expect(screen.queryByRole("progressbar", { name: "Checks" })).toBeNull();
    expect(screen.getByRole("main")).toBeDefined();
  });

  it("shows the preview page without navigation or loading screen", async () => {
    window.location.hash = "#/og";
    stubFetch();
    render(<App />);
    expect(await screen.findByText("744 of 744")).toBeDefined();
    expect(screen.queryByRole("navigation")).toBeNull();
    expect(screen.queryByRole("progressbar", { name: "Checks" })).toBeNull();
  });
});
