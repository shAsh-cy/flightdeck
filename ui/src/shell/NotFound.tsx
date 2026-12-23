import { useCanvas } from "../design/useCanvas";
import { drawRadar } from "./drawRadar";
import { MagneticButton } from "./MagneticButton";

interface Props {
  /** The address that was asked for, shown as text. */
  path: string;
  /** Where "Return to base" goes. */
  home: string;
}

/** "Page not found", inside the app and as 404.html. */
export function NotFound({ path, home }: Props) {
  const radar = useCanvas(drawRadar);
  return (
    <section className="lost" aria-labelledby="lost-title">
      <canvas ref={radar} className="lost__radar" role="img" aria-label="Radar with one track that ends at a contact that does not reply" />
      <div className="lost__words">
        <p className="plate">404: page not found</p>
        <h1 id="lost-title" className="lost__title">Off the flight plan</h1>
        <p className="lost__detail">
          Nothing is filed at <code>{path}</code>. The link may be old, or the address mistyped.
        </p>
        <MagneticButton href={home}>Return to base</MagneticButton>
      </div>
    </section>
  );
}
