// The loading screen's instruments: construction lines first, then the bezels drawn over them.
import { DURATION, easeInOut, easeOut } from "../design/motion";
import { cssColor, type Draw, type Frame } from "../design/useCanvas";

interface Palette {
  construction: string;
  bezel: string;
  sky: string;
  ink: string;
}

interface Instrument {
  x: number;
  y: number;
  r: number;
  /** 0 to 1: how far this instrument is drawn. */
  drawn: number;
}

/** Milliseconds between the starts of two instruments. */
const LAG = 70;
const DRAW_TIME = DURATION.slow;

function construction(ctx: CanvasRenderingContext2D, { x, y, r, drawn }: Instrument, colour: string): void {
  const reach = r * 1.22 * easeOut(drawn * 2);
  ctx.strokeStyle = colour;
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(x - reach, y);
  ctx.lineTo(x + reach, y);
  ctx.moveTo(x, y - reach);
  ctx.lineTo(x, y + reach);
  ctx.stroke();
  ctx.strokeRect(x - r, y - r, 2 * r, 2 * r);
}

function bezel(ctx: CanvasRenderingContext2D, { x, y, r, drawn }: Instrument, colour: string): void {
  const sweep = Math.PI * 2 * easeInOut(drawn);
  ctx.strokeStyle = colour;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.arc(x, y, r, -Math.PI / 2, -Math.PI / 2 + sweep);
  ctx.stroke();
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  for (let i = 0; i < 24 * easeInOut(drawn); i += 1) {
    const angle = -Math.PI / 2 + (i / 24) * Math.PI * 2;
    const inner = r * (i % 6 === 0 ? 0.84 : 0.91);
    ctx.moveTo(x + Math.cos(angle) * inner, y + Math.sin(angle) * inner);
    ctx.lineTo(x + Math.cos(angle) * r * 0.96, y + Math.sin(angle) * r * 0.96);
  }
  ctx.stroke();
}

/** A range display: two rings and the filed route. */
function range(ctx: CanvasRenderingContext2D, { x, y, r, drawn }: Instrument, colours: Palette): void {
  const grown = easeOut(drawn);
  ctx.strokeStyle = colours.bezel;
  for (const ring of [0.3, 0.58]) {
    ctx.beginPath();
    ctx.arc(x, y, r * ring * grown, 0, Math.PI * 2);
    ctx.stroke();
  }
  ctx.strokeStyle = colours.sky;
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  ctx.moveTo(x - r * 0.5, y + r * 0.45);
  ctx.lineTo(x - r * 0.5 + r * 0.45 * grown, y + r * 0.45 - r * 0.4 * grown);
  ctx.lineTo(x - r * 0.05 + r * 0.45 * grown, y + r * 0.05 - r * 0.5 * grown);
  ctx.stroke();
}

/** An attitude indicator that levels out as it is drawn. */
function attitude(ctx: CanvasRenderingContext2D, { x, y, r, drawn }: Instrument, colours: Palette): void {
  const tilt = (1 - easeOut(drawn)) * -0.5;
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(tilt);
  ctx.globalAlpha = easeOut(drawn) * 0.22;
  ctx.fillStyle = colours.sky;
  ctx.beginPath();
  ctx.arc(0, 0, r * 0.78, Math.PI, 0);
  ctx.fill();
  ctx.globalAlpha = 1;
  ctx.strokeStyle = colours.sky;
  ctx.lineWidth = 2;
  for (const [offset, half] of [[0, 0.78], [-0.28, 0.2], [-0.5, 0.12], [0.28, 0.2], [0.5, 0.12]] as const) {
    ctx.beginPath();
    ctx.moveTo(-r * half * easeOut(drawn), r * offset);
    ctx.lineTo(r * half * easeOut(drawn), r * offset);
    ctx.stroke();
  }
  ctx.restore();
  ctx.strokeStyle = colours.ink;
  ctx.lineWidth = 4;
  ctx.beginPath();
  ctx.moveTo(x - r * 0.52, y);
  ctx.lineTo(x - r * 0.24, y);
  ctx.lineTo(x - r * 0.14, y + r * 0.12);
  ctx.moveTo(x + r * 0.52, y);
  ctx.lineTo(x + r * 0.24, y);
  ctx.lineTo(x + r * 0.14, y + r * 0.12);
  ctx.stroke();
}

/** A gauge whose needle rises to its reading. */
function gauge(ctx: CanvasRenderingContext2D, { x, y, r, drawn }: Instrument, colours: Palette): void {
  const angle = Math.PI * (0.75 + 1.25 * easeInOut(drawn));
  ctx.strokeStyle = colours.sky;
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  ctx.arc(x, y, r * 0.66, Math.PI * 0.75, angle);
  ctx.stroke();
  ctx.strokeStyle = colours.ink;
  ctx.beginPath();
  ctx.moveTo(x, y);
  ctx.lineTo(x + Math.cos(angle) * r * 0.62, y + Math.sin(angle) * r * 0.62);
  ctx.stroke();
}

const FACES = [range, attitude, gauge] as const;
const SIZES = [0.8, 1, 0.8] as const;

function layout({ width, height, time }: Frame): Instrument[] {
  const r = Math.min(height * 0.4, width / 7.6);
  return SIZES.map((size, i) => ({
    x: width / 2 + (i - 1) * r * 2.35,
    y: height / 2,
    r: r * size,
    drawn: Math.min(1, Math.max(0, (time - i * LAG) / DRAW_TIME)),
  }));
}

/** Draws the three instruments for the running time, and stops once they are complete. */
export function bezelsFor(canvasColours: () => Palette): Draw {
  let palette: Palette | null = null;
  return (frame) => {
    palette ??= canvasColours();
    const colours = palette;
    layout(frame).forEach((instrument, i) => {
      construction(frame.ctx, instrument, colours.construction);
      bezel(frame.ctx, instrument, colours.bezel);
      FACES[i]?.(frame.ctx, instrument, colours);
    });
    return frame.time < DRAW_TIME + LAG * FACES.length;
  };
}

export function readPalette(element: Element): Palette {
  return {
    construction: cssColor(element, "--grid-line"),
    bezel: cssColor(element, "--border-strong"),
    sky: cssColor(element, "--track-baseline"),
    ink: cssColor(element, "--text"),
  };
}
