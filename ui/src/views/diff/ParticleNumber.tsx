import { useState } from "react";
import { cssColor, useCanvas, type Frame } from "../../design/useCanvas";
import type { Point } from "./flight/layout";
import { useThemeName } from "./flight/useBox";
import { FORMED, formation, particleAt, type Ink } from "./particles";

/** Draws the text once, off-screen, and reads which pixels it covers. */
function inkOf(text: string, width: number, height: number, family: string): Ink | null {
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(Math.round(width), 1);
  canvas.height = Math.max(Math.round(height), 1);
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (ctx === null) return null;
  ctx.font = `700 ${String(Math.round(height * 1.15))}px ${family}`;
  ctx.textBaseline = "alphabetic";
  ctx.fillText(text, 0, height * 0.94, width);
  const { data } = ctx.getImageData(0, 0, canvas.width, canvas.height);
  return { width: canvas.width, height: canvas.height, inked: (x, y) => (data[(y * canvas.width + x) * 4 + 3] ?? 0) > 127 };
}

/** The places of the particles, worked out once per canvas size. */
class Formation {
  private size = "";
  private places: Point[] = [];
  private readonly count: number;

  constructor(count: number) {
    this.count = count;
  }

  at({ ctx, width, height }: Frame): Point[] {
    const size = `${String(width)}x${String(height)}`;
    if (size !== this.size) {
      const ink = inkOf(String(this.count), width, height, getComputedStyle(ctx.canvas).fontFamily);
      this.places = ink === null ? [] : formation(ink, this.count);
      this.size = size;
    }
    return this.places;
  }
}

export function drawParticles(frame: Frame, places: readonly Point[], colour: string): boolean {
  const { ctx, time } = frame;
  ctx.fillStyle = colour;
  ctx.beginPath();
  places.forEach((place, i) => {
    const { x, y } = particleAt(i, place, frame, time);
    ctx.rect(x - 1, y - 1, 2, 2);
  });
  ctx.fill();
  return time < FORMED;
}

/** One particle per replayed trajectory; together they form their own count. Decorative: the value is beside it as text. */
export function ParticleNumber({ count }: { count: number }) {
  const [shape] = useState(() => new Formation(count));
  const theme = useThemeName();
  const canvas = useCanvas((frame) => drawParticles(frame, shape.at(frame), cssColor(frame.ctx.canvas, "--good")));
  return <canvas ref={canvas} className="particles" aria-hidden="true" data-fps="particles" data-particles={count} data-theme-drawn={theme} />;
}
