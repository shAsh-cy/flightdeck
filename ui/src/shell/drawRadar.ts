// The radar of the "page not found" view: one track that enters, then stops answering.
import { cssColor, SETTLED, type Draw, type Frame } from "../design/useCanvas";

const TURN_MS = 5200;
const FULL = Math.PI * 2;
/** Where the last contact was, as a bearing and a share of the radius. */
const LOST = { bearing: -0.62, range: 0.56 } as const;
/** The answered part of the track, from the rim inwards, in shares of the radius. */
const TRACK = [
  [-0.86, 0.5],
  [-0.58, 0.36],
  [-0.24, 0.22],
  [0.1, 0.02],
] as const;

interface Palette {
  line: string;
  bezel: string;
  sweep: string;
  ink: string;
}

interface Scope {
  ctx: CanvasRenderingContext2D;
  x: number;
  y: number;
  r: number;
}

function rings({ ctx, x, y, r }: Scope, colours: Palette): void {
  ctx.strokeStyle = colours.line;
  ctx.lineWidth = 1;
  for (const share of [0.25, 0.5, 0.75]) {
    ctx.beginPath();
    ctx.arc(x, y, r * share, 0, FULL);
    ctx.stroke();
  }
  ctx.beginPath();
  ctx.moveTo(x - r, y);
  ctx.lineTo(x + r, y);
  ctx.moveTo(x, y - r);
  ctx.lineTo(x, y + r);
  ctx.stroke();
  ctx.strokeStyle = colours.bezel;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.arc(x, y, r, 0, FULL);
  for (let i = 0; i < 36; i += 1) {
    const angle = (i / 36) * FULL;
    const inner = r * (i % 9 === 0 ? 0.93 : 0.965);
    ctx.moveTo(x + Math.cos(angle) * inner, y + Math.sin(angle) * inner);
    ctx.lineTo(x + Math.cos(angle) * r, y + Math.sin(angle) * r);
  }
  ctx.stroke();
}

function sweep({ ctx, x, y, r }: Scope, angle: number, colour: string): void {
  const trail = ctx.createConicGradient(angle, x, y);
  trail.addColorStop(0, `${colour}00`);
  trail.addColorStop(0.78, `${colour}00`);
  trail.addColorStop(0.9, `${colour}14`);
  trail.addColorStop(1, `${colour}4d`);
  ctx.fillStyle = trail;
  ctx.beginPath();
  ctx.arc(x, y, r, 0, FULL);
  ctx.fill();
  ctx.strokeStyle = colour;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.moveTo(x, y);
  ctx.lineTo(x + Math.cos(angle) * r, y + Math.sin(angle) * r);
  ctx.stroke();
}

function track({ ctx, x, y, r }: Scope, colour: string): void {
  ctx.strokeStyle = colour;
  ctx.fillStyle = colour;
  ctx.lineWidth = 2;
  ctx.beginPath();
  TRACK.forEach(([dx, dy], i) => {
    if (i === 0) ctx.moveTo(x + dx * r, y + dy * r);
    else ctx.lineTo(x + dx * r, y + dy * r);
  });
  ctx.stroke();
  for (const [dx, dy] of TRACK) {
    ctx.beginPath();
    ctx.arc(x + dx * r, y + dy * r, 3.5, 0, FULL);
    ctx.fill();
  }
}

/** How brightly the lost contact shows: lit as the sweep passes, then fading, never quite gone. */
function echo(angle: number): number {
  const since = (((angle - LOST.bearing) % FULL) + FULL) % FULL;
  return 0.35 + 0.65 * (1 - since / FULL) ** 2;
}

function lostContact({ ctx, x, y, r }: Scope, colours: Palette, strength: number): void {
  const [fromX, fromY] = TRACK[TRACK.length - 1] ?? [0, 0];
  const cx = x + Math.cos(LOST.bearing) * LOST.range * r;
  const cy = y + Math.sin(LOST.bearing) * LOST.range * r;
  ctx.strokeStyle = colours.ink;
  ctx.globalAlpha = strength;
  ctx.lineWidth = 1.5;
  ctx.setLineDash([4, 6]);
  ctx.beginPath();
  ctx.moveTo(x + fromX * r, y + fromY * r);
  ctx.lineTo(cx, cy);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(cx - 6, cy - 6);
  ctx.lineTo(cx + 6, cy + 6);
  ctx.moveTo(cx + 6, cy - 6);
  ctx.lineTo(cx - 6, cy + 6);
  for (const [sx, sy] of [[-1, -1], [1, -1], [1, 1], [-1, 1]] as const) {
    ctx.moveTo(cx + sx * 15, cy + sy * 8);
    ctx.lineTo(cx + sx * 15, cy + sy * 15);
    ctx.lineTo(cx + sx * 8, cy + sy * 15);
  }
  ctx.stroke();
  ctx.fillStyle = colours.ink;
  ctx.font = '700 12px "B612", sans-serif';
  ctx.textAlign = "center";
  ctx.fillText("NO REPLY", cx, cy - 24);
  ctx.globalAlpha = 1;
}

function readPalette(element: Element): Palette {
  return {
    line: cssColor(element, "--grid-line"),
    bezel: cssColor(element, "--border-strong"),
    sweep: cssColor(element, "--track-baseline"),
    ink: cssColor(element, "--text"),
  };
}

function scopeOf({ ctx, width, height }: Frame): Scope {
  return { ctx, x: width / 2, y: height / 2, r: Math.min(width, height) / 2 - 2 };
}

export const drawRadar: Draw = (frame) => {
  const colours = readPalette(frame.ctx.canvas);
  const scope = scopeOf(frame);
  // At rest the sweep stands just past the lost contact, where the contact is brightest.
  const angle = frame.time === SETTLED ? LOST.bearing + 0.25 : (frame.time / TURN_MS) * FULL - Math.PI / 2;
  rings(scope, colours);
  sweep(scope, angle, colours.sweep);
  track(scope, colours.sweep);
  lostContact(scope, colours, echo(angle));
  return true;
};
