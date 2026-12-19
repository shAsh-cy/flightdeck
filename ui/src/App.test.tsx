import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { App } from "./App";
import { stubFetch } from "./test-utils";

function go(hash: string) {
  act(() => {
    window.location.hash = hash;
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
}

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
    expect(screen.getByText('Nothing at "somewhere"')).toBeDefined();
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
