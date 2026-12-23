import type { CSSProperties, ReactNode } from "react";
import { Icon } from "../../components/Icon";
import { integer } from "../../lib/format";
import type { BoardStatus } from "./rows";

interface FlapProps {
  /** Position in the settling order of its group; the delay grows with it. */
  order: number;
  tone?: string;
  children: ReactNode;
}

/**
 * One split-flap tile. The final content is in the page from the start; two blank leaves
 * drawn by CSS cover it and fall away. A tile settles as a whole, not per character,
 * which keeps the number of animated layers small.
 */
export function Flap({ order, tone, children }: FlapProps) {
  const style: CSSProperties & Record<"--flap-order", number> = { "--flap-order": order };
  return (
    <span className={`flap${tone === undefined ? "" : ` flap--${tone}`}`} style={style}>
      {children}
    </span>
  );
}

export function StatusFlap({ status, order }: { status: BoardStatus; order: number }) {
  return (
    <Flap key={status.id} order={order} tone={status.id}>
      <Icon name={status.icon} />
      {status.word}
    </Flap>
  );
}

export function NumberFlap({ value, order }: { value: number; order: number }) {
  return <Flap key={value} order={order}>{integer(value)}</Flap>;
}

/** The same word and shape without the tile, for tables and the key. */
export function StatusWord({ status }: { status: BoardStatus }) {
  return (
    <span className={`status-word status-word--${status.id}`}>
      <Icon name={status.icon} /> {status.word}
    </span>
  );
}
