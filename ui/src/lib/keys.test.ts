import { describe, expect, it } from "vitest";
import { directionOf, ignoreShortcut } from "./keys";

function keyOn(target: EventTarget, init: KeyboardEventInit): KeyboardEvent {
  const event = new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init });
  target.dispatchEvent(event);
  return event;
}

describe("keys", () => {
  it("maps keys to directions", () => {
    expect(directionOf("ArrowRight")).toBe("next");
    expect(directionOf("n")).toBe("next");
    expect(directionOf("ArrowLeft")).toBe("previous");
    expect(directionOf("p")).toBe("previous");
    expect(directionOf("x")).toBeNull();
  });

  it("ignores keys typed into fields or with modifiers", () => {
    const input = document.body.appendChild(document.createElement("textarea"));
    const div = document.body.appendChild(document.createElement("div"));
    expect(ignoreShortcut(keyOn(input, { key: "n" }))).toBe(true);
    expect(ignoreShortcut(keyOn(div, { key: "n" }))).toBe(false);
    expect(ignoreShortcut(keyOn(div, { key: "n", ctrlKey: true }))).toBe(true);
    expect(ignoreShortcut(keyOn(window, { key: "n" }))).toBe(false);
    input.remove();
    div.remove();
  });
});
