import type { ReactNode } from "react";

interface DataTableProps {
  caption: ReactNode;
  headers: readonly string[];
  rows: readonly (readonly ReactNode[])[];
  /** Column indexes holding numbers: right aligned with tabular figures. */
  numeric?: readonly number[];
  rowKeys?: readonly string[];
}

/** A plain table. Wide tables scroll inside their own focusable region; on narrow screens each row stacks as a card with its column names. */
export function DataTable({ caption, headers, rows, numeric = [], rowKeys }: DataTableProps) {
  const cls = (i: number) => (numeric.includes(i) ? "num" : undefined);
  return (
    <div className="table-wrap" role="region" aria-label={typeof caption === "string" ? caption : "Table"} tabIndex={0}>
      <table className="table table--stack data-table">
        <caption>{caption}</caption>
        <thead>
          <tr>
            {headers.map((h, i) => (
              <th key={h} scope="col" className={cls(i)}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, r) => (
            <tr key={rowKeys?.[r] ?? r}>
              {row.map((cell, i) => (
                <td key={headers[i] ?? i} className={cls(i)} data-label={headers[i]}>
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
