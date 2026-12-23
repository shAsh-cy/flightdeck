import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { fixtures, settle, stubFetch } from "../test-utils";
import { LABEL_STORAGE_KEY } from "../lib/labels";
import { LabelView } from "./LabelView";

const FIRST = "3f9a1c07d2e84b6a9c0e5d1f7b2a4c86";

function renderView() {
  return render(<LabelView notice="simulated model, not a measurement of any LLM" regenerate="flightdeck report" />);
}

function stored(): unknown {
  return JSON.parse(window.localStorage.getItem(LABEL_STORAGE_KEY) ?? "null");
}

describe("LabelView", () => {
  it("shows one trajectory and labels it with buttons and keys", async () => {
    stubFetch();
    renderView();
    expect(await screen.findByText("Trajectory 1 of 3. 0 labelled.")).toBeDefined();
    expect(screen.getByText("Refunded 12.50 EUR to order O-1042 as refund R-0001")).toBeDefined();
    expect(screen.getByText("These trajectories are from the simulated model, not a measurement of any LLM.")).toBeDefined();
    await userEvent.click(screen.getByRole("button", { name: /^1 pass$/ }));
    expect(screen.getByRole("button", { name: /^1 pass$/ }).getAttribute("aria-pressed")).toBe("true");
    expect(stored()).toEqual([{ trajectory_id: FIRST, label: "pass", note: "" }]);
    await settle();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(screen.getByText("Trajectory 2 of 3. 1 labelled.")).toBeDefined();
    fireEvent.keyDown(window, { key: "2" });
    expect(screen.getByText("Trajectory 2 of 3. 2 labelled.")).toBeDefined();
    fireEvent.keyDown(window, { key: "9" });
    fireEvent.keyDown(window, { key: "p" });
    expect(screen.getByText("Trajectory 1 of 3. 2 labelled.")).toBeDefined();
    await userEvent.click(screen.getByRole("button", { name: /^1 pass$/ }));
    expect(screen.getByText("Trajectory 1 of 3. 1 labelled.")).toBeDefined();
  });

  it("hides the checker's verdict until it is asked for, per trajectory", async () => {
    stubFetch();
    renderView();
    await screen.findByText("Trajectory 1 of 3. 0 labelled.");
    expect(screen.queryByText(/^Checker:/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Show the checker's verdict" }));
    expect(screen.getByText(/^Checker:/)).toBeDefined();
    await settle();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(screen.queryByText(/^Checker:/)).toBeNull();
  });

  it("marks the verdict as a disclosure that can be closed again", async () => {
    stubFetch();
    renderView();
    const show = await screen.findByRole("button", { name: "Show the checker's verdict" });
    expect(show.getAttribute("aria-expanded")).toBe("false");
    expect(show.querySelector("svg")).not.toBeNull();
    await userEvent.click(show);
    const hide = screen.getByRole("button", { name: "Hide the checker's verdict" });
    expect(hide.getAttribute("aria-expanded")).toBe("true");
    await userEvent.click(hide);
    expect(screen.queryByText(/^Checker:/)).toBeNull();
  });

  it("shows a request only for steps that have one, and names injected faults", async () => {
    const set = fixtures.labels();
    const steps = set.items[0]?.trajectory.steps ?? [];
    const [first, second, third] = steps;
    if (first === undefined || second === undefined || third === undefined) throw new Error("fixture");
    first.request_text = "";
    first.status = "error";
    second.status = "fault";
    second.faults = [{ operator: "timeout_after_commit", channel: "tool", target: "issue_refund", params_text: "after 5 s" }];
    third.status = "fault";
    third.faults = [];
    stubFetch({ "data/labels.json": { json: set } });
    renderView();
    const list = await screen.findByRole("list", { name: "Recorded steps" });
    const items = within(list).getAllByRole("listitem");
    expect(within(items[0] as HTMLElement).queryByText("Request")).toBeNull();
    expect(within(items[0] as HTMLElement).getByText("Error")).toBeDefined();
    expect(within(items[1] as HTMLElement).getByText("Request")).toBeDefined();
    expect(items[1]?.textContent).toContain("Injected fault timeout_after_commit on tool target issue_refund (after 5 s)");
    expect(within(items[2] as HTMLElement).getByText("Fault")).toBeDefined();
  });

  it("keeps notes, and ignores shortcuts typed into the note", async () => {
    stubFetch();
    renderView();
    const note = await screen.findByRole("textbox", { name: "Note (optional)" });
    await userEvent.type(note, "n1");
    expect(screen.getByText("Trajectory 1 of 3. 0 labelled.")).toBeDefined();
    expect(stored()).toEqual([{ trajectory_id: FIRST, label: "", note: "n1" }]);
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(screen.getByRole<HTMLTextAreaElement>("textbox").value).toBe("n1");
  });

  it("restores labels from storage", async () => {
    window.localStorage.setItem(LABEL_STORAGE_KEY, JSON.stringify([{ trajectory_id: FIRST, label: "fail", note: "check" }]));
    stubFetch();
    renderView();
    expect(await screen.findByText("Trajectory 1 of 3. 1 labelled.")).toBeDefined();
    expect(screen.getByRole("button", { name: /^2 fail$/ }).getAttribute("aria-pressed")).toBe("true");
  });

  it("works in memory when localStorage throws", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("denied", "SecurityError");
    });
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    stubFetch();
    renderView();
    expect(await screen.findByText("Browser storage is unavailable")).toBeDefined();
    await settle();
    fireEvent.keyDown(window, { key: "1" });
    expect(screen.getByText("Trajectory 1 of 3. 1 labelled.")).toBeDefined();
    expect(setItem).not.toHaveBeenCalled();
  });

  it("falls back to memory when a write fails", async () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("full", "QuotaExceededError");
    });
    stubFetch();
    renderView();
    await screen.findByText("Trajectory 1 of 3. 0 labelled.");
    await settle();
    fireEvent.keyDown(window, { key: "2" });
    expect(screen.getByText("Browser storage is unavailable")).toBeDefined();
    expect(screen.getByText("Trajectory 1 of 3. 1 labelled.")).toBeDefined();
  });

  it("exports labels as a JSON download", async () => {
    const createObjectURL = vi.fn((blob: Blob) => (blob.size > 0 ? "blob:labels" : "blob:empty"));
    const revokeObjectURL = vi.fn();
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL, revokeObjectURL }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    stubFetch();
    renderView();
    const exportButton = await screen.findByRole("button", { name: "Export labels" });
    expect(exportButton).toHaveProperty("disabled", true);
    await settle();
    fireEvent.keyDown(window, { key: "1" });
    await userEvent.click(exportButton);
    expect(click).toHaveBeenCalled();
    const blob = createObjectURL.mock.calls[0]?.[0];
    expect(JSON.parse((await blob?.text()) ?? "")).toEqual([{ trajectory_id: FIRST, label: "pass", note: "" }]);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:labels");
    expect(screen.getByText("Exported 1 labels to labels.json.")).toBeDefined();
  });

  it("imports labels from a file and rejects invalid files", async () => {
    stubFetch();
    renderView();
    const input = await screen.findByLabelText<HTMLInputElement>("Import labels");
    const good = new File([JSON.stringify([{ trajectory_id: FIRST, label: "fail", note: "dup" }])], "mine.json", { type: "application/json" });
    await userEvent.upload(input, good);
    expect(await screen.findByText("Imported 1 labels from mine.json.")).toBeDefined();
    expect(screen.getByRole("button", { name: /^2 fail$/ }).getAttribute("aria-pressed")).toBe("true");
    const bad = new File([JSON.stringify([{ trajectory_id: FIRST, label: "great", note: "" }])], "bad.json", { type: "application/json" });
    await userEvent.upload(input, bad);
    expect(await screen.findByText(/Could not import bad.json: labels\[0\].label/)).toBeDefined();
    fireEvent.change(input, { target: { files: [] } });
  });

  it("has empty, error and loading states", async () => {
    stubFetch({ "data/labels.json": "pending" });
    const first = renderView();
    expect(screen.getByRole("status").textContent).toContain("Loading trajectories to label");
    first.unmount();

    stubFetch({ "data/labels.json": { json: { ...fixtures.labels(), items: [] } } });
    const second = renderView();
    expect(await screen.findByText("No trajectories to label")).toBeDefined();
    second.unmount();

    stubFetch({ "data/labels.json": { status: 500 } });
    renderView();
    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toContain("Could not load the labelling set");
    });
  });
});
