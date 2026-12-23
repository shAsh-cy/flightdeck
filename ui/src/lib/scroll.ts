import { prefersReducedMotion } from "./theme";

interface Span {
  top: number;
  bottom: number;
}

const MARGIN = 16;

/**
 * How far to scroll a box so a target inside it is visible. ``headroom`` is covered by a
 * sticky head. A target taller than the space left is aligned at its top, so its start shows.
 */
export function scrollDelta(box: Span, target: Span, headroom = 0): number {
  const tooTall = target.bottom - target.top > box.bottom - box.top - headroom - MARGIN;
  if (target.top < box.top + headroom || (tooTall && target.top > box.top + headroom)) return target.top - box.top - headroom;
  return target.bottom > box.bottom ? target.bottom - box.bottom + MARGIN : 0;
}

/** How far to scroll a box so a target inside it starts at its top, whatever is visible now. */
export function scrollToTop(box: Span, target: Span): number {
  return target.top - box.top;
}

/** Scrolls the container, and only the container, by what ``measure`` says about the target. */
export function scrollWithin(container: HTMLElement | null, selector: string, measure: (box: Span, target: Span) => number): void {
  const target = container?.querySelector(selector);
  if (container === null || target === null || target === undefined) return;
  const delta = measure(container.getBoundingClientRect(), target.getBoundingClientRect());
  if (delta !== 0 && typeof container.scrollBy === "function") {
    container.scrollBy({ top: delta, behavior: prefersReducedMotion() ? "auto" : "smooth" });
  }
}
