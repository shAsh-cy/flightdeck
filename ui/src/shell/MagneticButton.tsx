import type { ReactNode } from "react";

interface Props {
  children: ReactNode;
  /** With href it is a link, without it a button. */
  href?: string;
  onClick?: () => void;
}

/** Primary action. */
export function MagneticButton({ children, href, onClick }: Props) {
  const body = <span className="magnetic__body">{children}</span>;
  if (href !== undefined) return <a className="button button--primary magnetic" href={href} onClick={onClick}>{body}</a>;
  return <button type="button" className="button button--primary magnetic" onClick={onClick}>{body}</button>;
}
