/** True when a key press belongs to a text field or carries a modifier, so shortcuts must ignore it. */
export function ignoreShortcut(event: KeyboardEvent): boolean {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return true;
  const target = event.target;
  if (!(target instanceof HTMLElement)) return false;
  return target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName);
}

export type Direction = "next" | "previous";

/** ArrowRight or n moves forward; ArrowLeft or p moves back. */
export function directionOf(key: string): Direction | null {
  if (key === "ArrowRight" || key === "n") return "next";
  if (key === "ArrowLeft" || key === "p") return "previous";
  return null;
}
