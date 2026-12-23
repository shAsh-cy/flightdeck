import { useRef, type PointerEvent, type ReactNode } from "react";
import { prefersReducedMotion } from "../lib/theme";

interface Props {
  children: ReactNode;
  /** With href it is a link, without it a button. */
  href?: string;
  onClick?: () => void;
}

/** Share of the pointer's distance from the centre that the button and its label follow. */
const PULL = 0.22;
const LABEL_PULL = 0.12;

interface Centre {
  x: number;
  y: number;
}

function translate(x: number, y: number): string {
  return `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`;
}

function pull(element: HTMLElement, x: number, y: number): void {
  element.style.transform = translate(x * PULL, y * PULL);
  const label = element.firstElementChild;
  if (label instanceof HTMLElement) label.style.transform = translate(x * LABEL_PULL, y * LABEL_PULL);
}

/** Pointer handlers that lean the element towards a mouse. Touch and reduced motion leave it still. */
function useMagnet() {
  // The centre at rest: measured on entry, because the element moves while it is pulled.
  const centre = useRef<Centre | null>(null);
  const onPointerEnter = (event: PointerEvent<HTMLElement>) => {
    if (event.pointerType !== "mouse" || prefersReducedMotion()) return;
    const box = event.currentTarget.getBoundingClientRect();
    centre.current = { x: box.left + box.width / 2, y: box.top + box.height / 2 };
    event.currentTarget.dataset.pulled = "";
  };
  const onPointerMove = (event: PointerEvent<HTMLElement>) => {
    if (centre.current === null) return;
    pull(event.currentTarget, event.clientX - centre.current.x, event.clientY - centre.current.y);
  };
  const onPointerLeave = (event: PointerEvent<HTMLElement>) => {
    centre.current = null;
    delete event.currentTarget.dataset.pulled;
    pull(event.currentTarget, 0, 0);
  };
  return { onPointerEnter, onPointerMove, onPointerLeave };
}

/** Primary action. It leans towards the mouse pointer and springs back when it leaves. */
export function MagneticButton({ children, href, onClick }: Props) {
  const magnet = useMagnet();
  const body = <span className="magnetic__body">{children}</span>;
  if (href !== undefined) return <a className="button button--primary magnetic" href={href} onClick={onClick} {...magnet}>{body}</a>;
  return <button type="button" className="button button--primary magnetic" onClick={onClick} {...magnet}>{body}</button>;
}
