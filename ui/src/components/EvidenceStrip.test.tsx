import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { FIXTURES, isCommand } from "../test-utils";
import { LoadError } from "../lib/load";
import { checkEvidence } from "../lib/schemas";
import { EvidenceStrip } from "./EvidenceStrip";

const evidence = checkEvidence(structuredClone(FIXTURES["data/evidence.json"]), "evidence");

describe("EvidenceStrip", () => {
  it("shows four items with value, label, detail and command", () => {
    render(<EvidenceStrip resource={{ status: "ready", data: evidence }} retry={vi.fn()} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(4);
    expect(screen.getByText("744 of 744")).toBeDefined();
    expect(screen.getByText(isCommand("make exp-local"))).toBeDefined();
    expect(screen.getByText("Not run")).toBeDefined();
    expect(screen.getAllByText("Simulated model")).toHaveLength(2);
  });

  it("states the simulated notice once when an item is simulated", () => {
    const { rerender } = render(<EvidenceStrip resource={{ status: "ready", data: evidence }} retry={vi.fn()} notice="simulated model, not a measurement of any LLM" />);
    expect(screen.getByText("Items marked Simulated model are from the simulated model, not a measurement of any LLM.")).toBeDefined();
    const real = { items: evidence.items.map((item) => ({ ...item, simulated: false })) };
    rerender(<EvidenceStrip resource={{ status: "ready", data: real }} retry={vi.fn()} notice="simulated model, not a measurement of any LLM" />);
    expect(screen.queryByText(/Items marked Simulated model/)).toBeNull();
  });

  it("labels a smoke item as a pipeline check", () => {
    const first = evidence.items[0];
    if (first === undefined) throw new Error("fixture");
    render(<EvidenceStrip resource={{ status: "ready", data: { items: [{ ...first, status: "smoke" }] } }} retry={vi.fn()} />);
    expect(screen.getByText("Pipeline check, not a result")).toBeDefined();
  });

  it("has loading, empty and error states", () => {
    const retry = vi.fn();
    const { rerender } = render(<EvidenceStrip resource={{ status: "loading" }} retry={retry} />);
    expect(screen.getByRole("status").textContent).toBe("Loading evidence");
    rerender(<EvidenceStrip resource={{ status: "ready", data: { items: [] } }} retry={retry} />);
    expect(screen.getByText("No evidence has been generated yet.")).toBeDefined();
    rerender(<EvidenceStrip resource={{ status: "error", error: new LoadError("fetch", "data/evidence.json", "HTTP 404") }} retry={retry} />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalled();
  });
});
