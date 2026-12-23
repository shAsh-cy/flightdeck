import type { CSSProperties, ReactNode } from "react";
import { Icon } from "../../components/Icon";
import { integer } from "../../lib/format";
import type { BoardStatus } from "./rows";

interface FlapProps {
  /** Position in the settling order of its group; the delay grows with it. Without one the tile is still. */
  order?: number | null;
  tone?: string;
  children: ReactNode;
}

/**
 * One split-flap tile: a slot and the leaf that swings into it. The final content is in
 * the page from the start. The leaf turns as a whole, so a tile is one animated layer
 * whose text is painted once.
 */
export function Flap({ order = null, tone, children }: FlapProps) {
  const style: (CSSProperties & Record<"--flap-order", number>) | undefined = order === null ? undefined : { "--flap-order": order };
  return (
    <span className={`flap${tone === undefined ? "" : ` flap--${tone}`}`}>
      <span className={`flap__leaf${order === null ? "" : " flap__leaf--moving"}`} style={style}>{children}</span>
    </span>
  );
}

export function StatusFlap({ status, order }: { status: BoardStatus; order: number | null }) {
  return (
    <Flap key={status.id} order={order} tone={status.id}>
      <Icon name={status.icon} />
      {status.word}
    </Flap>
  );
}

export function NumberFlap({ value, order }: { value: number; order: number | null }) {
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
