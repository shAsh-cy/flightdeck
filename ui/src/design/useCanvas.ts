import { useEffect, useRef, type RefObject } from "react";
import { prefersReducedMotion } from "../lib/theme";

export interface Frame {
  ctx: CanvasRenderingContext2D;
  /** Size in CSS pixels; the context is already scaled for the device pixel ratio. */
  width: number;
  height: number;
  /** Milliseconds of visible running time since the loop started. */
  time: number;
}

/** Draws one frame. Returns true while the animation needs another frame. */
export type Draw = (frame: Frame) => boolean;

/** Running time given to the single frame drawn under reduced motion: past every animation. */
export const SETTLED = 1e9;

/** Browsers clamp huge canvases; 2 is sharp enough and keeps the fill cost bounded. */
const MAX_RATIO = 2;

function fit(canvas: HTMLCanvasElement): { width: number; height: number; ratio: number } {
  const { width, height } = canvas.getBoundingClientRect();
  const ratio = Math.min(window.devicePixelRatio, MAX_RATIO);
  const [w, h] = [Math.round(width * ratio), Math.round(height * ratio)];
  if (canvas.width !== w) canvas.width = w;
  if (canvas.height !== h) canvas.height = h;
  return { width, height, ratio };
}

/** A canvas loop that stops when it is off-screen, when the tab is hidden or when draw is done. */
export class CanvasLoop {
  private frame = 0;
  private elapsed = 0;
  private last: number | null = null;
  private visible = false;
  private readonly canvas: HTMLCanvasElement;
  private readonly draw: () => Draw;

  constructor(canvas: HTMLCanvasElement, draw: () => Draw) {
    this.canvas = canvas;
    this.draw = draw;
  }

  setVisible(visible: boolean): void {
    this.visible = visible;
    if (visible) this.wake();
    else this.stop();
  }

  /** Requests a frame: call it when the data or the size changed. */
  wake(): void {
    if (!this.visible || document.hidden || this.frame !== 0) return;
    this.frame = requestAnimationFrame(this.tick);
  }

  stop(): void {
    cancelAnimationFrame(this.frame);
    this.frame = 0;
    this.last = null;
  }

  private readonly tick = (now: number): void => {
    this.frame = 0;
    this.elapsed += this.last === null ? 0 : now - this.last;
    this.last = now;
    const ctx = this.canvas.getContext("2d");
    if (ctx === null) return;
    const { width, height, ratio } = fit(this.canvas);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const still = prefersReducedMotion();
    const more = this.draw()({ ctx, width, height, time: still ? SETTLED : this.elapsed });
    if (more && !still) this.wake();
    else this.last = null;
  };
}

function watch(canvas: HTMLCanvasElement, loop: CanvasLoop): () => void {
  const onVisibility = () => {
    if (document.hidden) loop.stop();
    else loop.wake();
  };
  const onResize = () => { loop.wake(); };
  const inView = new IntersectionObserver((entries) => { loop.setVisible(entries.some((e) => e.isIntersecting)); });
  const resized = new ResizeObserver(onResize);
  inView.observe(canvas);
  resized.observe(canvas);
  document.addEventListener("visibilitychange", onVisibility);
  return () => {
    loop.stop();
    inView.disconnect();
    resized.disconnect();
    document.removeEventListener("visibilitychange", onVisibility);
  };
}

/**
 * Runs `draw` on a canvas. Colours come from tokens: read them with `cssColor` inside
 * draw. The latest `draw` is always used, and a new one wakes a loop that had finished.
 */
export function useCanvas(draw: Draw): RefObject<HTMLCanvasElement | null> {
  const ref = useRef<HTMLCanvasElement>(null);
  const latest = useRef(draw);
  const loop = useRef<CanvasLoop | null>(null);
  useEffect(() => {
    latest.current = draw;
    loop.current?.wake();
  }, [draw]);
  useEffect(() => {
    const canvas = ref.current;
    if (canvas === null || typeof IntersectionObserver === "undefined" || typeof ResizeObserver === "undefined") return;
    const running = new CanvasLoop(canvas, () => latest.current);
    loop.current = running;
    return watch(canvas, running);
  }, []);
  return ref;
}

/** The value of a colour token, for example cssColor(canvas, "--track-baseline"). */
export function cssColor(element: Element, token: `--${string}`): string {
  return getComputedStyle(element).getPropertyValue(token).trim();
}
