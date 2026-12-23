/** Motion constants for canvas code, in milliseconds. tokens.css holds the same values for CSS. */
export const DURATION = { quick: 120, base: 200, slow: 420, reveal: 900 } as const;
export const STAGGER = 28;

/** Cubic ease-out: fast start, soft landing. Input and output are 0 to 1. */
export function easeOut(t: number): number {
  return 1 - (1 - clamp01(t)) ** 3;
}

/** Cubic ease-in-out, input and output 0 to 1. */
export function easeInOut(t: number): number {
  const x = clamp01(t);
  return x < 0.5 ? 4 * x ** 3 : 1 - (-2 * x + 2) ** 3 / 2;
}

export function clamp01(t: number): number {
  return Math.min(1, Math.max(0, t));
}
