import { clamp01, DURATION, easeInOut } from "../../design/motion";
import type { Point } from "./flight/layout";

/** Which pixels of a drawn text are inked: ``inked(x, y)`` for integer pixels. */
export interface Ink {
  width: number;
  height: number;
  inked: (x: number, y: number) => boolean;
}

/** "744 of 744" as its two counts; null for any other value. */
export function parseCount(value: string): { done: number; total: number } | null {
  const match = /^([\d,]+) of ([\d,]+)$/.exec(value);
  if (match === null) return null;
  const [done, total] = [match[1], match[2]].map((part) => Number((part ?? "").replaceAll(",", "")));
  return done === undefined || total === undefined ? null : { done, total };
}

function grid(ink: Ink, gap: number): Point[] {
  const points: Point[] = [];
  for (let y = gap / 2; y < ink.height; y += gap) {
    for (let x = gap / 2; x < ink.width; x += gap) {
      if (ink.inked(Math.floor(x), Math.floor(y))) points.push({ x, y });
    }
  }
  return points;
}

const FINEST = 0.5;

/**
 * ``count`` places inside the inked shape, on a square grid as coarse as the count allows, so
 * the shape reads as a dot matrix. Surplus grid places are dropped evenly. Fewer places are
 * returned only when the shape is too small for the count.
 */
export function formation(ink: Ink, count: number): Point[] {
  let [fine, coarse] = [FINEST, Math.max(ink.width, ink.height)];
  for (let i = 0; i < 18; i += 1) {
    const middle = (fine + coarse) / 2;
    if (grid(ink, middle).length >= count) fine = middle;
    else coarse = middle;
  }
  const places = grid(ink, fine);
  if (places.length <= count) return places;
  return Array.from({ length: count }, (_, i) => places[Math.floor((i * places.length) / count)]).filter((p) => p !== undefined);
}

/** A repeatable value from 0 to 1 for a particle, so every visit shows the same scatter. */
export function scatter(index: number, salt: number): number {
  const wave = Math.sin((index + 1) * 12.9898 + salt * 78.233) * 43758.5453;
  return wave - Math.floor(wave);
}

const SPREAD = DURATION.slow;

/** When the last particle has arrived. */
export const FORMED = SPREAD + DURATION.reveal;

/** Where a particle is: it starts scattered over the box and settles into its place. */
export function particleAt(index: number, target: Point, box: { width: number; height: number }, time: number): Point {
  const t = easeInOut(clamp01((time - scatter(index, 3) * SPREAD) / DURATION.reveal));
  const start = { x: scatter(index, 1) * box.width, y: scatter(index, 2) * box.height };
  return { x: start.x + (target.x - start.x) * t, y: start.y + (target.y - start.y) * t };
}
