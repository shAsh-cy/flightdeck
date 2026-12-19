import type { ReactNode } from "react";
import type { Tone } from "../lib/format";
import { Icon, type IconName } from "./Icon";

interface BadgeProps {
  tone?: Tone;
  icon?: IconName;
  children: ReactNode;
}

/** A short label. Tone sets colour; the text and the icon carry the meaning. */
export function Badge({ tone = "neutral", icon, children }: BadgeProps) {
  return (
    <span className={`badge badge--${tone}`}>
      {icon !== undefined && <Icon name={icon} />}
      <span>{children}</span>
    </span>
  );
}

const TONE_ICONS: Record<Tone, IconName> = {
  good: "check",
  bad: "cross",
  warn: "alert",
  fault: "fault",
  neutral: "circle",
};

export function toneIcon(tone: Tone): IconName {
  return TONE_ICONS[tone];
}
