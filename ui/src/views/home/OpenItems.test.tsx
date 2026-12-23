import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import openItems from "../../test-fixtures/open-items.json";
import { copy, isCommand, stubFetch } from "../../test-utils";
import { OpenItems } from "./OpenItems";

const URL = "data/open-items.json";

describe("OpenItems", () => {
  it("counts experiments and lists every item with its status, detail and command", async () => {
    stubFetch({ [URL]: { json: openItems } });
    const { container } = render(<OpenItems />);
    expect(screen.getByRole("status").textContent).toContain("Loading the experiment checklist");
    expect(await screen.findByRole("heading", { name: "4 of 7 experiments complete" })).toBeDefined();
    const items = within(screen.getByRole("list")).getAllByRole("listitem");
    expect(items.map((i) => i.querySelector(".open-item__status")?.textContent.trim())).toEqual([
      "Complete", "Partly run", "Complete", "Not run", "Not run", "Complete", "Complete", "Not run",
    ]);
    expect(items[1]?.textContent).toContain("Tier 2 (local model, with M09 and M10) was not run");
    expect(within(items[3] as HTMLElement).getByText(isCommand("make exp-local"))).toBeDefined();
    expect(items.every((i) => i.querySelector(".open-item__status svg") !== null)).toBe(true);
    expect(container.querySelectorAll(".open-items__done")).toHaveLength(4);
    expect(container.querySelectorAll(".open-items__open")).toHaveLength(3);
    expect(screen.getByText(/counts once, when every part is complete/)).toBeDefined();
  });

  it("says when nothing is left", async () => {
    const all = copy(openItems.items).filter((i) => i.id !== "E4b").map((i) => ({ ...i, status: "complete" }));
    stubFetch({ [URL]: { json: { items: all, complete: 7, total: 7 } } });
    render(<OpenItems />);
    expect(await screen.findByRole("heading", { name: "7 of 7 experiments complete" })).toBeDefined();
    expect(screen.getByText("Nothing is left to run.")).toBeDefined();
    expect(screen.queryByText("Not run")).toBeNull();
  });

  it("shows an error with a retry", async () => {
    stubFetch({ [URL]: { status: 404 } });
    render(<OpenItems />);
    expect((await screen.findByRole("alert")).textContent).toContain("Could not load the experiment checklist");
    stubFetch({ [URL]: { json: openItems } });
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "4 of 7 experiments complete" })).toBeDefined();
  });
});
