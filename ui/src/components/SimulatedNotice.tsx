import { Badge } from "./Badge";

/** The label every result of the simulated model carries. */
export function SimulatedNotice({ notice }: { notice: string }) {
  return (
    <p className="simulated">
      <Badge tone="warn" icon="alert">Simulated</Badge> <span>{notice}</span>
    </p>
  );
}
