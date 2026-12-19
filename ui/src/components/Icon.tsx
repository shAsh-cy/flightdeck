export type IconName =
  | "check"
  | "cross"
  | "alert"
  | "fault"
  | "circle"
  | "square"
  | "triangle"
  | "diamond"
  | "sun"
  | "moon"
  | "chevron-down"
  | "chevron-right"
  | "equal"
  | "not-equal"
  | "clock";

const PATHS: Record<IconName, string> = {
  check: "M3 8.5l3 3 7-7",
  cross: "M4 4l8 8M12 4l-8 8",
  alert: "M8 2l6.5 12h-13zM8 6.5v3.5M8 12v.5",
  fault: "M9 1.5L3.5 9H8l-1 5.5L12.5 7H8z",
  circle: "M8 3a5 5 0 1 0 0.01 0z",
  square: "M3.5 3.5h9v9h-9z",
  triangle: "M8 2.5l6 10.5H2z",
  diamond: "M8 2l6 6-6 6-6-6z",
  sun: "M8 5a3 3 0 1 0 0.01 0zM8 1v2M8 13v2M1 8h2M13 8h2M3 3l1.4 1.4M11.6 11.6L13 13M3 13l1.4-1.4M11.6 4.4L13 3",
  moon: "M12.5 10.5A5.5 5.5 0 0 1 5.5 3.5a5.5 5.5 0 1 0 7 7z",
  "chevron-down": "M4 6l4 4 4-4",
  "chevron-right": "M6 4l4 4-4 4",
  equal: "M3.5 6h9M3.5 10h9",
  "not-equal": "M3.5 6h9M3.5 10h9M10.5 3l-5 10",
  clock: "M8 2.5a5.5 5.5 0 1 0 0.01 0zM8 5v3.2l2.2 1.4",
};

const FILLED: ReadonlySet<IconName> = new Set(["circle", "square", "triangle", "diamond", "fault"]);

interface IconProps {
  name: IconName;
  /** Text alternative. Without it the icon is decorative and hidden from assistive technology. */
  label?: string;
}

export function Icon({ name, label }: IconProps) {
  const a11y = label === undefined ? { "aria-hidden": true } : { role: "img", "aria-label": label };
  return (
    <svg className={`icon${FILLED.has(name) ? " icon--filled" : ""}`} viewBox="0 0 16 16" focusable="false" {...a11y}>
      <path d={PATHS[name]} />
    </svg>
  );
}
