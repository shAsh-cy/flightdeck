const STEPS = [1, 1.5, 2, 3, 4, 5, 6, 8, 10];

/** The full scale of a gauge: the next round number at or above the largest value it must show. */
export function fullScale(max: number): number {
  if (max <= 0) return 1;
  const unit = 10 ** Math.floor(Math.log10(max));
  return (STEPS.find((s) => s * unit >= max) ?? 10) * unit;
}

/** Needle angle in degrees on a half-circle dial: -90 at zero, 90 at full scale. */
export function needleAngle(value: number, full: number): number {
  const share = Math.min(Math.max(value / full, 0), 1);
  return share * 180 - 90;
}
