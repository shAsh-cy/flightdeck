// Geometry of the band chart, in CSS pixels. Pure functions, so the margins can be tested.

const HEIGHT = 320;
const TOP = 34;
const BOTTOM = 56;
const LEFT = 48;
/** An upper bound for the mean advance of a 12 px B612 bold character. */
const CHAR_W = 7.6;
const LABEL_GAP = 16;

export interface Layout {
  width: number;
  height: number;
  left: number;
  right: number;
  bottom: number;
  ks: number[];
  x: (k: number) => number;
  y: (value: number) => number;
}

export function textWidth(text: string): number {
  return text.length * CHAR_W;
}

/** The right margin holds the longest end label, so no label is cut at any width. */
export function chartLayout(width: number, maxK: number, labels: readonly string[]): Layout {
  const labelW = Math.max(0, ...labels.map(textWidth));
  const [left, right, bottom] = [LEFT, width - LABEL_GAP - labelW, HEIGHT - BOTTOM];
  return {
    width,
    height: HEIGHT,
    left,
    right,
    bottom,
    ks: Array.from({ length: maxK }, (_, i) => i + 1),
    x: (k) => left + ((k - 1) / (maxK - 1)) * (right - left),
    y: (value) => TOP + (1 - Math.min(Math.max(value, 0), 1)) * (bottom - TOP),
  };
}

interface Bounds {
  min: number;
  max: number;
}

const UNBOUNDED: Bounds = { min: -Infinity, max: Infinity };

/** Spreads end labels apart so they never overlap, inside the bounds; keeps their order. */
export function spreadLabels(ys: readonly number[], gap: number, bounds: Bounds = UNBOUNDED): number[] {
  const order = ys.map((y, i) => ({ y, i })).sort((a, b) => a.y - b.y);
  const placed: number[] = new Array<number>(ys.length).fill(0);
  let last = -Infinity;
  for (const { y, i } of order) {
    last = Math.max(y, last + gap, bounds.min);
    placed[i] = last;
  }
  let next = bounds.max;
  for (const { i } of [...order].reverse()) {
    placed[i] = Math.min(placed[i] ?? 0, next);
    next = (placed[i] ?? 0) - gap;
  }
  return placed;
}
